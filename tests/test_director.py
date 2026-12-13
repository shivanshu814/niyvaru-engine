import json

import httpx
import pytest
from factories import project

from niyvaru_engine.director import (
    MAX_PROMPT_CHARS,
    Director,
    apply_shot_prompts,
    brief_from_text,
    parse_brief,
    route_facts,
)
from niyvaru_engine.errors import RemoteError


def chat_reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def director(handler) -> Director:
    return Director("http://llm.test/v1", "m", transport=httpx.MockTransport(handler))


def test_parse_brief_clamps_and_cleans():
    text = 'Sure! ```json\n{"from": " Hotel  A ", "to": "Gate", "scene": "families", "mood": "dusk",'
    text += ' "walk_shots": 40, "title": "A walk"}\n```'
    brief = parse_brief(text)
    assert (brief.origin, brief.destination, brief.walk_shots, brief.title) == (
        "Hotel A",
        "Gate",
        6,
        "A walk",
    )
    assert brief.to_json()["from"] == "Hotel A"


def test_parse_brief_drops_negated_phrases_and_bad_numbers():
    brief = parse_brief('{"from": "A", "to": "B", "scene": "no crowds", "mood": "rain", "walk_shots": "x"}')
    assert brief.scene == ""
    assert brief.mood == "rain"
    assert brief.walk_shots == 3


@pytest.mark.parametrize("text", ["no json here", "{not json}", "[1, 2]", '{"from": "", "to": "B"}'])
def test_parse_brief_rejects_bad_answers(text):
    with pytest.raises(RemoteError):
        parse_brief(text)


def test_apply_shot_prompts_keeps_template_for_bad_or_missing_answers():
    shots = project().shots
    answer = json.dumps(
        {
            "shots": [
                {"id": "01", "image_prompt": "Aerial view of old town roofs", "motion_prompt": "slow drift"},
                {"id": "02", "image_prompt": "Street with the Kaaba not visible", "motion_prompt": "walk"},
                {"id": "03", "image_prompt": "Shaded arcade", "motion_prompt": "never stop"},
            ]
        }
    )
    out, kept = apply_shot_prompts(shots, answer)
    assert out[0].image_prompt == "Aerial view of old town roofs"
    assert out[0].label == shots[0].label  # labels stay from data
    assert out[1] == shots[1]  # negation rejected
    assert out[2].image_prompt == "Shaded arcade"
    assert out[2].motion_prompt == shots[2].motion_prompt  # negated motion replaced by template
    assert kept == ["02"]


def test_apply_shot_prompts_needs_a_list():
    with pytest.raises(RemoteError):
        apply_shot_prompts(project().shots, '{"shots": "none"}')


def test_route_facts_carry_only_data():
    facts = route_facts(project())
    assert facts["walk"]["meters"] == 1000
    assert [s["id"] for s in facts["shots"]] == ["01", "02", "03"]


@pytest.mark.parametrize(
    ("prompt", "origin", "destination"),
    [
        ("walk from Hotel A to the Gate", "Hotel A", "the Gate"),
        ("Eiffel Tower to Louvre Museum, Paris.", "Eiffel Tower", "Louvre Museum, Paris"),
        ("Shibuya -> Meiji Shrine", "Shibuya", "Meiji Shrine"),
    ],
)
def test_brief_from_text(prompt, origin, destination):
    brief = brief_from_text(prompt)
    assert (brief.origin, brief.destination) == (origin, destination)


def test_brief_from_text_needs_two_places():
    with pytest.raises(ValueError, match="from <place> to <place>"):
        brief_from_text("something beautiful")


def test_director_brief_sends_system_and_prompt():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        assert request.url.path == "/v1/chat/completions"
        return chat_reply('{"from": "A", "to": "B", "title": "T"}')

    d = director(handler)
    assert d.brief("  A   to B ").origin == "A"
    assert seen["model"] == "m"
    assert seen["messages"][1]["content"] == "A to B"
    d.close()


def test_director_write_shots_round_trip():
    def handler(request: httpx.Request) -> httpx.Response:
        facts = json.loads(json.loads(request.content)["messages"][1]["content"])
        shots = [
            {"id": s["id"], "image_prompt": f"scene {s['id']}", "motion_prompt": "glide"}
            for s in facts["shots"]
        ]
        return chat_reply(json.dumps({"shots": shots}))

    shots, kept = director(handler).write_shots(project())
    assert [s.image_prompt for s in shots] == ["scene 01", "scene 02", "scene 03"]
    assert kept == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx.Response(200, text="not json"),
    ],
)
def test_director_bad_responses_raise_remote_error(response):
    with pytest.raises(RemoteError):
        director(lambda r: response).brief("A to B")


def test_director_unreachable_raises_remote_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(RemoteError, match="unreachable"):
        director(handler).brief("A to B")


@pytest.mark.parametrize("prompt", ["   ", "x" * (MAX_PROMPT_CHARS + 1)])
def test_director_rejects_bad_prompts_before_calling(prompt):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no call expected")

    with pytest.raises(ValueError):
        director(handler).brief(prompt)


def test_director_sends_api_key_and_low_reasoning_for_gpt_oss():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return chat_reply('{"from": "A", "to": "B"}')

    d = Director(
        "http://llm.test/v1", "openai/gpt-oss-120b", api_key="k", transport=httpx.MockTransport(handler)
    )
    d.brief("A to B")
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["reasoning_effort"] == "low"
    plain = director(lambda r: chat_reply('{"from": "A", "to": "B"}'))
    assert "authorization" not in plain._client.headers


def test_settings_keep_the_director_key_out_of_repr():
    from niyvaru_engine.config import Settings

    s = Settings.from_env({"NIYVARU_DIRECTOR_API_KEY": "secret-key"})
    assert s.director_api_key == "secret-key"
    assert "secret-key" not in repr(s)
