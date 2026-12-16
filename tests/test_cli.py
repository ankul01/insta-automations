"""CLI exit code and doctor checks."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from reel_factory.cli import app

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

runner = CliRunner()


def test_doctor_success_with_mocks() -> None:
    with (
        patch("reel_factory.cli.platform.python_version", return_value="3.12.8"),
        patch("reel_factory.cli.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"),
        patch("reel_factory.cli.Path.cwd", return_value=Path(__file__).resolve().parent.parent),
    ):
        result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0


def test_doctor_fails_without_ffprobe() -> None:
    def which(name: str) -> str | None:
        if name == "ffprobe":
            return None
        return f"/usr/bin/{name}"

    with (
        patch("reel_factory.cli.platform.python_version", return_value="3.12.8"),
        patch("reel_factory.cli.shutil.which", side_effect=which),
        patch("reel_factory.cli.Path.cwd", return_value=Path(__file__).resolve().parent.parent),
    ):
        result = runner.invoke(app, ["doctor"])
    assert result.exit_code != 0


def test_validate_golden_exit_zero() -> None:
    result = runner.invoke(
        app,
        [
            "validate",
            "--manifest",
            str(EXAMPLES / "reel2_golden_manifest.json"),
            "--analysis",
            str(EXAMPLES / "reel2_sample_analysis.json"),
            "--broll-index",
            str(EXAMPLES / "reel2_broll_index.json"),
        ],
    )
    assert result.exit_code == 0


def test_validate_errors_exit_one() -> None:
    manifest = EXAMPLES / "reel2_golden_manifest.json"
    result = runner.invoke(
        app,
        [
            "validate",
            "--manifest",
            str(manifest),
            "--analysis",
            str(EXAMPLES / "reel2_sample_analysis.json"),
        ],
    )
    assert result.exit_code == 1


def test_validate_manifest_with_errors_exit_one(tmp_path: Path) -> None:
    import json

    bad_manifest = json.loads((EXAMPLES / "reel2_golden_manifest.json").read_text(encoding="utf-8"))
    bad_manifest["segments"][0]["start"] = -1.0
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "validate",
            "--manifest",
            str(path),
            "--analysis",
            str(EXAMPLES / "reel2_sample_analysis.json"),
            "--broll-index",
            str(EXAMPLES / "reel2_broll_index.json"),
        ],
    )
    assert result.exit_code == 1


def test_prep_rejects_non_positive_target_short_edge(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"stub")
    result = runner.invoke(
        app,
        [
            "prep",
            "--input",
            str(clip),
            "--target-short-edge",
            "0",
        ],
    )
    assert result.exit_code != 0