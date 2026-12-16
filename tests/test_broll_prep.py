"""Offline tests for b-roll contact sheet preparation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from reel_factory.broll_prep import (
    _fit_tile,
    prepare_broll_sheets,
    upsert_broll_entry,
)
from reel_factory.schema import BrollClipMeta

runner = __import__("typer.testing", fromlist=["CliRunner"]).CliRunner()
app = __import__("reel_factory.cli", fromlist=["app"]).app


def _run_ffmpeg(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg fixture failed")


@pytest.fixture
def landscape_broll(tmp_path: Path) -> Path:
    out = tmp_path / "wide.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=2:size=1280x720:rate=24",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out),
        ]
    )
    return out


def test_prepare_broll_landscape_not_stretched(landscape_broll: Path) -> None:
    from reel_factory.broll_prep import _extract_frame_ffmpeg

    frame = _extract_frame_ffmpeg(landscape_broll, 0.5)
    tile = _fit_tile(frame)
    assert tile.size == (320, 540)
    assert frame.width > frame.height
    # Contained image should not fill full tile width when aspect is preserved.
    rgb = tile.convert("RGB")
    center = rgb.getpixel((160, 270))
    edge = rgb.getpixel((10, 270))
    assert center != edge


def test_prepare_broll_sheets_creates_jpeg(
    landscape_broll: Path,
    tmp_path: Path,
    capsys,
) -> None:
    broll_dir = tmp_path / "Broll"
    broll_dir.mkdir()
    clip = broll_dir / "wide.mp4"
    clip.write_bytes(landscape_broll.read_bytes())
    sheets = tmp_path / "sheets"
    paths = prepare_broll_sheets(
        broll_dir=broll_dir,
        index_path=tmp_path / "missing_index.json",
        sheets_dir=sheets,
    )
    assert len(paths) == 1
    img = Image.open(paths[0])
    assert img.size == (960, 540)
    captured = capsys.readouterr()
    assert str(paths[0]) in captured.out


def test_prepare_skips_after_upsert(landscape_broll: Path, tmp_path: Path) -> None:
    broll_dir = tmp_path / "Broll"
    broll_dir.mkdir()
    clip = broll_dir / "wide.mp4"
    clip.write_bytes(landscape_broll.read_bytes())
    from reel_factory.broll_prep import _file_sha256

    digest = _file_sha256(clip)
    clip_id = digest[:12]
    index_path = broll_dir / "index.json"
    entry = BrollClipMeta(
        clip_id=clip_id,
        source_path=str(clip),
        duration=2.0,
        sha256=digest,
        filename=clip.name,
    )
    upsert_broll_entry(index_path, entry)
    paths = prepare_broll_sheets(
        broll_dir=broll_dir,
        index_path=index_path,
        sheets_dir=tmp_path / "sheets",
    )
    assert paths == []


def test_upsert_broll_entry_atomic(tmp_path: Path) -> None:
    index_path = tmp_path / "index.json"
    entry = BrollClipMeta(
        clip_id="abc123",
        source_path="Broll/a.mp4",
        duration=1.0,
        sha256="deadbeef",
        filename="a.mp4",
    )
    upsert_broll_entry(index_path, entry)
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert payload["clips"]["abc123"]["sha256"] == "deadbeef"
    assert not index_path.with_suffix(".json.tmp").exists()


def test_cli_broll_prep_requires_ffprobe(tmp_path: Path) -> None:
    def which(cmd: str) -> str | None:
        return "/usr/bin/ffmpeg" if cmd == "ffmpeg" else None

    with patch("reel_factory.cli.shutil.which", side_effect=which):
        result = runner.invoke(
            app,
            ["broll-prep", "--broll-dir", str(tmp_path)],
        )
    assert result.exit_code == 1


def test_cli_broll_prep_invokes_prepare(tmp_path: Path) -> None:
    with (
        patch("reel_factory.cli.shutil.which", return_value="/usr/bin/tool"),
        patch("reel_factory.cli.prepare_broll_sheets") as prep_mock,
    ):
        result = runner.invoke(
            app,
            ["broll-prep", "--broll-dir", str(tmp_path)],
        )
    assert result.exit_code == 0
    prep_mock.assert_called_once()

