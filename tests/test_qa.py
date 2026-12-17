"""Visual QA strip and collision detection tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from reel_factory.cli import app
from reel_factory.qa import (
    PREVIEW_HEIGHT,
    PREVIEW_WIDTH,
    QA_STRIP_LABELS,
    QaReport,
    QaViolation,
    _scale_y_to_preview,
    generate_qa_artifacts,
    qa_frame_timestamps,
    rect_intersects_preview_dead_zone,
    report_passed,
)
from reel_factory.schema import (
    AnalysisResult,
    CaptionHighlight,
    FaceMetrics,
    InfoCardOverlay,
    OverlayRect,
    ReelManifest,
    SourceClipInfo,
    TimedBullet,
    TimelineSegment,
    WordTiming,
)

runner = CliRunner()


def _speaker_manifest(
    *,
    framing_mode: str = "standard_safe",
    overlays: list | None = None,
    segments: list[TimelineSegment] | None = None,
) -> ReelManifest:
    segs = segments or [
        TimelineSegment(
            type="speaker",
            source_path="clip.mp4",
            start=0.0,
            end=2.0,
            pip_position="none",
            is_final_outro=True,
        )
    ]
    return ReelManifest(
        schema_version="3.0",
        reel_id="qa-fixture",
        framing_mode=framing_mode,  # type: ignore[arg-type]
        top_header_text="Header",
        hook_badge_text="Hook line",
        segments=segs,
        overlays=overlays or [],
    )


def _basic_analysis(*, chin: float | None = None) -> AnalysisResult:
    return AnalysisResult(
        schema_version="3.0",
        reel_id="qa-fixture",
        primary_clip=SourceClipInfo(source_path="clip.mp4", duration=2.0),
        words=[],
        face=FaceMetrics(chin_y_p95=chin),
    )


def _write_compliant_masks(mask_dir: Path) -> None:
    mask_dir.mkdir(parents=True, exist_ok=True)
    img = Image.new("L", (PREVIEW_WIDTH, PREVIEW_HEIGHT), 0)
    for label in QA_STRIP_LABELS:
        img.save(mask_dir / f"{label}.png")


def test_generate_qa_artifacts_passes_compliant_synthetic(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    manifest = _speaker_manifest()
    analysis = _basic_analysis()
    mask_dir = tmp_path / "preview_overlay_mask"
    _write_compliant_masks(mask_dir)
    out_dir = tmp_path / "out"

    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        analysis,
        None,
        out_dir,
        overlay_mask_dir=mask_dir,
    )

    assert report.passed
    assert report.violations == []
    assert (out_dir / "qa_strip.jpg").is_file()
    assert (out_dir / "qa_ig_mask.jpg").is_file()
    assert (out_dir / "qa_report.json").is_file()
    payload = json.loads((out_dir / "qa_report.json").read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert not (out_dir / ".qa_frames").exists()


def test_qa_warns_mask_missing_standalone(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    manifest = _speaker_manifest()
    analysis = _basic_analysis()
    out_dir = tmp_path / "out"
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        analysis,
        None,
        out_dir,
        overlay_mask_dir=tmp_path / "missing_masks",
    )
    assert report.passed
    assert any(v.code == "QA_MASK_MISSING" for v in report.violations)


def test_qa_fails_overlay_bottom_ig_zone(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    rect = OverlayRect(x1=200, y1=1500, x2=400, y2=1580)
    overlay = InfoCardOverlay(
        type="info_card",
        start=0.5,
        end=2.0,
        rect=rect,
        title="T",
        bullets=[TimedBullet(text="b", start=0.5, end=2.0)],
    )
    manifest = _speaker_manifest(overlays=[overlay])
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        _basic_analysis(),
        None,
        tmp_path / "out",
        overlay_mask_dir=None,
    )
    assert not report.passed
    assert any(v.code == "QA_IG_BOTTOM" for v in report.violations)


def test_qa_fails_overlay_right_rail(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    rect = OverlayRect(x1=950, y1=1200, x2=1060, y2=1400)
    overlay = InfoCardOverlay(
        type="info_card",
        start=0.5,
        end=2.0,
        rect=rect,
        title="T",
        bullets=[TimedBullet(text="b", start=0.5, end=2.0)],
    )
    manifest = _speaker_manifest(overlays=[overlay])
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        _basic_analysis(),
        None,
        tmp_path / "out",
    )
    assert not report.passed
    assert any(v.code == "QA_IG_RAIL" for v in report.violations)


def test_qa_fails_alpha_mask_right_rail(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    manifest = _speaker_manifest()
    mask_dir = tmp_path / "masks"
    mask_dir.mkdir(parents=True)
    blank = np.zeros((PREVIEW_HEIGHT, PREVIEW_WIDTH), dtype=np.uint8)
    rail = blank.copy()
    rail[500, 460:] = 200
    for label in QA_STRIP_LABELS:
        Image.fromarray(rail if label == "hook" else blank).save(mask_dir / f"{label}.png")

    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        _basic_analysis(),
        None,
        tmp_path / "out",
        overlay_mask_dir=mask_dir,
    )
    assert not report.passed
    assert any(v.code == "QA_IG_RAIL" for v in report.violations)


def test_qa_fails_chin_speaker_overlay(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    rect = OverlayRect(x1=80, y1=1080, x2=400, y2=1200)
    overlay = InfoCardOverlay(
        type="info_card",
        start=0.5,
        end=3.0,
        rect=rect,
        title="T",
        bullets=[TimedBullet(text="b", start=0.5, end=3.0)],
    )
    manifest = _speaker_manifest(framing_mode="full_bleed_chin_safe", overlays=[overlay])
    analysis = _basic_analysis(chin=1100.0)
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        analysis,
        None,
        tmp_path / "out",
    )
    assert not report.passed
    assert any(v.code == "QA_CHIN" for v in report.violations)


def test_qa_skips_chin_on_broll_pip(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    segments = [
        TimelineSegment(
            type="broll",
            broll_clip_id="b1",
            start=0.0,
            end=1.0,
            pip_position="bottom_left",
        ),
        TimelineSegment(
            type="speaker",
            source_path="clip.mp4",
            start=0.0,
            end=2.0,
            pip_position="none",
            is_final_outro=True,
        ),
    ]
    manifest = _speaker_manifest(
        framing_mode="full_bleed_chin_safe",
        segments=segments,
    )
    analysis = _basic_analysis(chin=1100.0)
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        manifest,
        analysis,
        None,
        tmp_path / "out",
    )
    assert not any(v.code == "QA_CHIN" for v in report.violations)


def test_qa_ig_mask_all_cells(
    synthetic_portrait_clip: Path,
    tmp_path: Path,
) -> None:
    mask_dir = tmp_path / "masks"
    _write_compliant_masks(mask_dir)
    chin = 1100.0
    report = generate_qa_artifacts(
        synthetic_portrait_clip,
        _speaker_manifest(framing_mode="full_bleed_chin_safe"),
        _basic_analysis(chin=chin),
        None,
        tmp_path / "out",
        overlay_mask_dir=mask_dir,
    )
    with Image.open(report.qa_strip_path) as strip, Image.open(report.qa_ig_mask_path) as mask:
        assert strip.size == (PREVIEW_WIDTH * 3, PREVIEW_HEIGHT * 2)
        assert mask.size == strip.size
        arr = np.array(mask)
    chin_row = _scale_y_to_preview(chin + 40)
    top_band = _scale_y_to_preview(250) // 2
    for col in range(3):
        for row in range(2):
            x0 = col * PREVIEW_WIDTH
            y0 = row * PREVIEW_HEIGHT
            cell = arr[y0 : y0 + PREVIEW_HEIGHT, x0 : x0 + PREVIEW_WIDTH]
            assert int(cell[:top_band, 10, 0].mean()) > int(cell[:top_band, 10, 1].mean())
            assert int(cell[chin_row, PREVIEW_WIDTH // 2, 1]) > int(
                cell[chin_row, PREVIEW_WIDTH // 2, 0]
            )
            assert int(cell[chin_row, PREVIEW_WIDTH // 2, 1]) >= 180


def test_qa_caption_timestamp_prefers_highlight_word() -> None:
    manifest = _speaker_manifest().model_copy(
        update={"caption_highlights": [CaptionHighlight(text="target", start=0.0, end=1.0)]},
    )
    analysis = _basic_analysis().model_copy(
        update={
            "words": [
                WordTiming(word="other", start=0.1, end=0.3),
                WordTiming(word="target", start=0.4, end=0.6),
            ],
        },
    )
    frames = qa_frame_timestamps(manifest, analysis)
    assert frames["caption"] == pytest.approx(0.5, abs=0.05)


def test_cli_qa_exit_codes(tmp_path: Path) -> None:
    video = tmp_path / "preview.mp4"
    video.write_bytes(b"x")
    manifest = tmp_path / "m.json"
    analysis = tmp_path / "a.json"
    manifest.write_text(_speaker_manifest().model_dump_json(), encoding="utf-8")
    analysis.write_text(_basic_analysis().model_dump_json(), encoding="utf-8")

    ok_report = QaReport(
        passed=True,
        violations=[],
        qa_strip_path=tmp_path / "qa_strip.jpg",
        qa_ig_mask_path=tmp_path / "qa_ig_mask.jpg",
        frames={},
    )
    fail_report = QaReport(
        passed=False,
        violations=[
            QaViolation(code="QA_IG_BOTTOM", severity="error", message="bad"),
        ],
        qa_strip_path=tmp_path / "qa_strip.jpg",
        qa_ig_mask_path=tmp_path / "qa_ig_mask.jpg",
        frames={},
    )

    with patch("reel_factory.cli.generate_qa_artifacts", return_value=ok_report):
        ok = runner.invoke(
            app,
            [
                "qa",
                "--video",
                str(video),
                "--manifest",
                str(manifest),
                "--analysis",
                str(analysis),
            ],
        )
    assert ok.exit_code == 0

    with patch("reel_factory.cli.generate_qa_artifacts", return_value=fail_report):
        bad = runner.invoke(
            app,
            [
                "qa",
                "--video",
                str(video),
                "--manifest",
                str(manifest),
                "--analysis",
                str(analysis),
            ],
        )
    assert bad.exit_code == 1


def test_dead_zone_mask_scale() -> None:
    rail_rect = OverlayRect(x1=950, y1=1200, x2=1000, y2=1300)
    assert rect_intersects_preview_dead_zone(rail_rect)
    safe_rect = OverlayRect(x1=100, y1=400, x2=500, y2=700)
    assert not rect_intersects_preview_dead_zone(safe_rect)


def test_report_passed_ignores_warnings() -> None:
    violations = [
        QaViolation(code="QA_MASK_MISSING", severity="warning", message="m"),
    ]
    assert report_passed(violations)