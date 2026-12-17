"""Shared fixtures for reel_factory tests."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from reel_factory.schema import AnalysisResult, BrollIndex, ReelManifest

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def pytest_configure(config: pytest.Config) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError(
            "ffmpeg and ffprobe must be on PATH for reel_factory media tests "
            "(install FFmpeg; tests must not skip when tools are missing)."
        )


def _run_ffmpeg(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg fixture generation failed")


@pytest.fixture
def golden_manifest() -> ReelManifest:
    data = json.loads((EXAMPLES / "reel2_golden_manifest.json").read_text(encoding="utf-8"))
    return ReelManifest.model_validate(data)


@pytest.fixture
def sample_analysis() -> AnalysisResult:
    data = json.loads((EXAMPLES / "reel2_sample_analysis.json").read_text(encoding="utf-8"))
    return AnalysisResult.model_validate(data)


@pytest.fixture
def broll_index() -> BrollIndex:
    data = json.loads((EXAMPLES / "reel2_broll_index.json").read_text(encoding="utf-8"))
    return BrollIndex.model_validate(data)


@pytest.fixture
def tmp_media_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def synthetic_av_clip(tmp_media_dir: Path) -> Path:
    out = tmp_media_dir / "synthetic_av.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=2:size=640x360:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+write_colr",
            "-c:a",
            "aac",
            str(out),
        ]
    )
    return out


@pytest.fixture
def synthetic_video_only(tmp_media_dir: Path) -> Path:
    out = tmp_media_dir / "synthetic_video_only.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=2:size=640x360:rate=24",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out),
        ]
    )
    return out


@pytest.fixture
def synthetic_hdr_clip(tmp_media_dir: Path) -> Path:
    out = tmp_media_dir / "synthetic_hdr.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=2:size=320x240:rate=24",
            "-vf",
            (
                "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,"
                "format=yuv420p"
            ),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+write_colr",
            str(out),
        ]
    )
    return out


@pytest.fixture
def synthetic_portrait_clip(tmp_media_dir: Path) -> Path:
    out = tmp_media_dir / "synthetic_portrait.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=2:size=540x960:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:duration=2",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+write_colr",
            str(out),
        ]
    )
    return out


@pytest.fixture
def narration_wav(tmp_media_dir: Path) -> Path:
    out = tmp_media_dir / "narration.wav"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=3.5",
            str(out),
        ]
    )
    return out


@pytest.fixture
def render_media_tree(
    tmp_path: Path, synthetic_av_clip: Path, sfx_wav_dir: Path
) -> dict[str, Path]:
    primary = tmp_path / "primary.mp4"
    broll = tmp_path / "broll.mp4"
    primary.write_bytes(synthetic_av_clip.read_bytes())
    broll.write_bytes(synthetic_av_clip.read_bytes())
    assets_sfx = Path(__file__).resolve().parent.parent / "assets" / "sfx"
    return {
        "media_root": tmp_path,
        "primary": primary,
        "broll": broll,
        "sfx_dir": assets_sfx,
        "work_dir": tmp_path / "work",
        "export_dir": tmp_path / "Export",
    }


@pytest.fixture
def sfx_wav_dir(tmp_media_dir: Path) -> Path:
    sfx_dir = tmp_media_dir / "sfx"
    sfx_dir.mkdir()
    for kind in ("whoosh", "pop"):
        _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=880:duration=0.25",
                str(sfx_dir / f"{kind}.wav"),
            ]
        )
    return sfx_dir