import stat
from pathlib import Path

import pytest

from niyvaru_engine.config import Settings
from niyvaru_engine.errors import ConfigError, QuotaError, RemoteError, RenderError
from niyvaru_engine.render.hf_space import HFSpaceLTX, HFSpaceWan
from niyvaru_engine.render.mflux import MfluxZImage


class FakeClient:
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.kwargs: dict = {}

    def predict(self, *args, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.result, 7


def backend(cls, client, token="t"):
    return cls(token, client_factory=lambda space, tok: client)


@pytest.fixture
def frame(tmp_path: Path) -> Path:
    p = tmp_path / "01.png"
    p.write_bytes(b"png")
    return p


def test_wan_copies_the_returned_video_and_pins_the_seed(tmp_path, frame):
    video = tmp_path / "remote.mp4"
    video.write_bytes(b"mp4")
    client = FakeClient(result={"video": str(video)})
    out = tmp_path / "clips" / "01.mp4"
    backend(HFSpaceWan, client).animate(frame, "walk", out, 5.0, 42)
    assert out.read_bytes() == b"mp4"
    assert client.kwargs["seed"] == 42
    assert client.kwargs["randomize_seed"] is False
    assert not list(out.parent.glob(".*partial*"))


def test_ltx_accepts_a_plain_path_result(tmp_path, frame):
    video = tmp_path / "remote.mp4"
    video.write_bytes(b"mp4")
    out = tmp_path / "01.mp4"
    backend(HFSpaceLTX, FakeClient(result=str(video))).animate(frame, "walk", out, 5.0, 1)
    assert out.is_file()


def test_quota_errors_become_quota_error(tmp_path, frame):
    client = FakeClient(error=RuntimeError("You have exceeded your ZeroGPU quota (120s requested)"))
    with pytest.raises(QuotaError):
        backend(HFSpaceWan, client).animate(frame, "walk", tmp_path / "o.mp4", 5.0, 1)


def test_other_errors_become_remote_error(tmp_path, frame):
    with pytest.raises(RemoteError, match="boom"):
        backend(HFSpaceWan, FakeClient(error=RuntimeError("boom"))).animate(
            frame, "w", tmp_path / "o.mp4", 5, 1
        )


def test_missing_video_file_is_a_remote_error(tmp_path, frame):
    with pytest.raises(RemoteError, match="video from wan: no file"):
        backend(HFSpaceWan, FakeClient(result="/nope.mp4")).animate(frame, "w", tmp_path / "o.mp4", 5, 1)


def test_space_unreachable_is_a_remote_error(tmp_path, frame):
    def factory(space, token):
        raise ConnectionError("dns")

    with pytest.raises(RemoteError, match="cannot reach"):
        HFSpaceWan("t", client_factory=factory).animate(frame, "w", tmp_path / "o.mp4", 5, 1)


@pytest.mark.parametrize("seconds", [0.5, 9.0])
def test_duration_is_bounded(tmp_path, frame, seconds):
    with pytest.raises(ValueError):
        backend(HFSpaceWan, FakeClient()).animate(frame, "w", tmp_path / "o.mp4", seconds, 1)


def test_space_backend_requires_a_token():
    with pytest.raises(ValueError):
        HFSpaceWan("")


def fake_mflux(tmp_path: Path, body: str) -> str:
    script = tmp_path / "mflux"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_mflux_writes_output_and_passes_token_via_env(tmp_path):
    # The fake writes the value of HF_TOKEN into the --output path (last argument).
    binary = fake_mflux(tmp_path, 'for a; do out="$a"; done; printf "%s" "$HF_TOKEN" > "$out"\n')
    out = tmp_path / "k" / "01.png"
    MfluxZImage(binary, hf_token="secret").render("p", out, 1280, 720, 1)
    assert out.read_text() == "secret"


def test_mflux_failure_raises_and_cleans_up(tmp_path):
    binary = fake_mflux(tmp_path, 'echo "out of memory" >&2; exit 1\n')
    out = tmp_path / "01.png"
    with pytest.raises(RenderError, match="out of memory"):
        MfluxZImage(binary).render("p", out, 1280, 720, 1)
    assert not out.exists()


def test_mflux_checks_binary_and_size(tmp_path):
    with pytest.raises(ConfigError):
        MfluxZImage(str(tmp_path / "missing")).render("p", tmp_path / "o.png", 1280, 720, 1)
    with pytest.raises(ValueError):
        MfluxZImage("x").render("p", tmp_path / "o.png", 1281, 720, 1)
    with pytest.raises(ValueError):
        MfluxZImage("x", quantize=7)


def test_settings_token_from_env_then_file(tmp_path):
    token_file = tmp_path / ".hf_token"
    token_file.write_text(" from-file \n")
    s = Settings(projects_dir=tmp_path, hf_token_file=token_file)
    assert s.hf_token({"HF_TOKEN": "from-env"}) == "from-env"
    assert s.hf_token({}) == "from-file"


def test_settings_token_missing(tmp_path):
    with pytest.raises(ConfigError):
        Settings(projects_dir=tmp_path).hf_token({})
    with pytest.raises(ConfigError, match="not found"):
        Settings(projects_dir=tmp_path, hf_token_file=tmp_path / "nope").hf_token({})


def test_settings_from_env_reads_overrides(tmp_path):
    s = Settings.from_env({"NIYVARU_PROJECTS_DIR": str(tmp_path), "NIYVARU_FFMPEG_BIN": "/x/ffmpeg"})
    assert s.projects_dir == tmp_path
    assert s.ffmpeg_bin == "/x/ffmpeg"


class GalleryClient:
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.args: tuple = ()

    def predict(self, *args, **kwargs):
        self.args = args
        if self.error:
            raise self.error
        return self.result


def test_zimage_space_renders_16_9_with_a_pinned_seed(tmp_path):
    from niyvaru_engine.render.hf_space import HFSpaceZImage

    remote = tmp_path / "remote.webp"
    remote.write_bytes(b"img")
    client = GalleryClient(result=([{"image": {"path": str(remote)}, "caption": None}], "11", 11))
    out = tmp_path / "keyframes" / "01.png"
    backend(HFSpaceZImage, client).render("a street", out, 1280, 720, 11)
    assert out.read_bytes() == b"img"
    assert client.args[:6] == ("a street", "1280x720 ( 16:9 )", 11, 9, 3.0, False)


@pytest.mark.parametrize(
    ("result", "match"),
    [
        ((), "returned no image"),
        (([],), "returned no image"),
        (([{"image": {"path": None}}],), "no image file"),
    ],
)
def test_zimage_space_rejects_empty_results(tmp_path, result, match):
    from niyvaru_engine.render.hf_space import HFSpaceZImage

    with pytest.raises(RemoteError, match=match):
        backend(HFSpaceZImage, GalleryClient(result=result)).render("p", tmp_path / "o.png", 1280, 720, 1)


def test_zimage_space_maps_quota_and_rejects_odd_sizes(tmp_path):
    from niyvaru_engine.render.hf_space import HFSpaceZImage

    quota = GalleryClient(error=RuntimeError("You have exceeded your free ZeroGPU quota"))
    with pytest.raises(QuotaError):
        backend(HFSpaceZImage, quota).render("p", tmp_path / "o.png", 1280, 720, 1)
    with pytest.raises(ValueError, match="16:9"):
        backend(HFSpaceZImage, GalleryClient()).render("p", tmp_path / "o.png", 1000, 1000, 1)


def test_quota_message_is_plain_and_keeps_the_wait():
    from niyvaru_engine.render.hf_space import _quota_message

    raw = "AppError: You have exceeded your free ZeroGPU quota (60s requested vs. 29s left). "
    raw += "Try again in 23:11:36."
    text = _quota_message("z-image", raw)
    assert "about 23 h 11 min" in text
    assert "AppError" not in text
    assert "Try again later" in _quota_message("wan", "quota exceeded")
