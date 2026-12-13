import pytest
from factories import project

from niyvaru_engine import cli
from niyvaru_engine.store import ProjectStore


@pytest.fixture
def projects_env(tmp_path, monkeypatch):
    monkeypatch.setenv("NIYVARU_PROJECTS_DIR", str(tmp_path))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("NIYVARU_HF_TOKEN_FILE", raising=False)
    ProjectStore(tmp_path, "test-route").save(project())
    return tmp_path


def test_show_prints_the_plan(projects_env, capsys):
    assert cli.main(["show", "test-route"]) == 0
    out = capsys.readouterr().out
    assert "Hotel A -> Gate B: 1000 m" in out
    assert "02   0.50  Middle" in out


def test_missing_project_exits_2(projects_env):
    assert cli.main(["show", "nope"]) == 2


def test_wan_without_token_exits_2(projects_env):
    assert cli.main(["clips", "test-route", "-m", "wan"]) == 2


def test_unknown_shot_exits_2(projects_env):
    assert cli.main(["clips", "test-route", "-m", "stills", "--shot", "9"]) == 2


def test_parser_rejects_unknown_model():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["clips", "x", "-m", "sora"])


def test_shot_ids_are_zero_padded():
    assert cli._only(["3", "04"]) == ["03", "04"]


def test_studio_command_wires_the_app(monkeypatch, tmp_path):
    import uvicorn

    seen = {}

    def run(app, host, port, log_level):
        seen.update(app=app, host=host, port=port)

    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setenv("NIYVARU_PROJECTS_DIR", str(tmp_path))
    monkeypatch.setenv("NIYVARU_DIRECTOR_URL", "off")
    assert cli.main(["studio", "--port", "8123"]) == 0
    assert (seen["host"], seen["port"]) == ("127.0.0.1", 8123)
    assert seen["app"].title == "Niyvaru Studio"
