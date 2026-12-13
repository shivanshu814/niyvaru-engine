import json

import pytest
from factories import STRAIGHT, landmark, place, project, route, shot

from niyvaru_engine.errors import NotFoundError
from niyvaru_engine.models import Project, Shot
from niyvaru_engine.plan.shots import plan_shots
from niyvaru_engine.store import ProjectStore, slugify, write_atomic

ORIGIN = place("Hotel A", lon=STRAIGHT[0][0])
DEST = place("Gate B", lon=STRAIGHT[-1][0])


def test_plan_has_aerial_origin_walks_and_arrival_in_order():
    shots = plan_shots(ORIGIN, DEST, route(), [], walk_shots=3)
    assert [s.id for s in shots] == ["01", "02", "03", "04", "05", "06"]
    assert [s.progress for s in shots] == [0.0, 0.0, 0.25, 0.5, 0.75, 1.0]
    assert shots[1].label == "Hotel A"
    assert shots[-1].label == "Gate B"
    assert "above Testville" in shots[0].image_prompt


def test_plan_without_landmarks_varies_walk_scenes_and_labels_distance():
    shots = plan_shots(ORIGIN, DEST, route(distance_m=800), [], walk_shots=3)
    walks = shots[2:5]
    assert len({s.image_prompt for s in walks}) == 3
    assert [s.label for s in walks] == ["200 m", "400 m", "600 m"]


def test_plan_anchors_walk_shots_on_nearby_landmarks_once_each():
    lms = [landmark("Old Fort", STRAIGHT[2][0]), landmark("Clock", STRAIGHT[7][0])]
    shots = plan_shots(ORIGIN, DEST, route(), lms, walk_shots=3)
    labels = [s.label for s in shots[2:5]]
    assert labels.count("Old Fort") == 1
    assert labels.count("Clock") == 1
    assert "walking past Old Fort" in shots[2].image_prompt


def test_plan_never_uses_origin_or_destination_as_a_landmark():
    shots = plan_shots(ORIGIN, DEST, route(), [landmark("Gate B", STRAIGHT[5][0])], walk_shots=1)
    assert shots[2].label != "Gate B"


def test_plan_adds_context_and_never_asks_for_text():
    shots = plan_shots(ORIGIN, DEST, route(), [], walk_shots=2, context="pilgrims in white")
    assert all("pilgrims in white" in s.image_prompt for s in shots[1:])
    assert not any("text" in s.image_prompt.lower() for s in shots)


@pytest.mark.parametrize("n", [0, 7])
def test_plan_rejects_walk_shot_count_out_of_range(n):
    with pytest.raises(ValueError):
        plan_shots(ORIGIN, DEST, route(), [], walk_shots=n)


@pytest.mark.parametrize(("sid", "progress"), [("01", -0.1), ("01", 1.1), ("", 0.5), ("0/1", 0.5)])
def test_shot_validates_id_and_progress(sid, progress):
    with pytest.raises(ValueError):
        Shot(id=sid, label="x", progress=progress, image_prompt="p", motion_prompt="m")


def test_project_json_round_trip():
    original = project()
    original.context = "ctx"
    assert Project.from_json(json.loads(json.dumps(original.to_json()))) == original


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Address Jabal Omar to King Fahd Gate", "address-jabal-omar-to-king-fahd-gate"),
        ("Café @ 1,2", "cafe-1-2"),
        ("!!!", "route"),
    ],
)
def test_slugify(text, slug):
    assert slugify(text) == slug


def test_store_rejects_unsafe_slug(tmp_path):
    with pytest.raises(ValueError):
        ProjectStore(tmp_path, "../escape")


def test_store_paths_and_load_missing(tmp_path):
    s = ProjectStore(tmp_path, "r")
    assert s.clip("wan", "03") == tmp_path / "r" / "clips" / "wan" / "03.mp4"
    assert s.output("wan").name == "r-wan.mp4"
    with pytest.raises(NotFoundError, match="niyvaru plan"):
        s.load()


def test_store_save_then_load(tmp_path):
    s = ProjectStore(tmp_path, "test-route")
    s.save(project(shots=[shot("01")]))
    assert s.load().shots[0].id == "01"


def test_write_atomic_leaves_no_temp_file_on_failure(tmp_path, monkeypatch):
    target = tmp_path / "a.json"
    write_atomic(target, "old")

    def boom(self, other):
        raise OSError("disk full")

    monkeypatch.setattr("pathlib.Path.replace", boom)
    with pytest.raises(OSError):
        write_atomic(target, "new")
    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]


def test_settings_treat_empty_env_values_as_unset():
    from niyvaru_engine.config import Settings

    s = Settings.from_env(
        {"NIYVARU_FFMPEG_BIN": "", "NIYVARU_DIRECTOR_URL": " ", "NIYVARU_DIRECTOR_MODEL": "q"}
    )
    assert s.ffmpeg_bin == "ffmpeg"
    assert s.director_url == Settings.director_url
    assert s.director_model == "q"
