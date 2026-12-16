"""Validator rule coverage."""

from __future__ import annotations

import copy

import pytest

from reel_factory.schema import ReelManifest
from reel_factory.validator import (
    _output_timeline,
    _reel_duration,
    validate_manifest,
)


def _clone_manifest(golden_manifest: ReelManifest) -> dict:
    return copy.deepcopy(golden_manifest.model_dump(mode="json"))


def test_output_timeline_and_reel_duration(golden_manifest: ReelManifest) -> None:
    rows = _output_timeline(golden_manifest.segments)
    assert rows[0][1] == 0.0
    for seg, out_start, out_end in rows:
        assert out_end - out_start == pytest.approx(seg.end - seg.start)
    assert _reel_duration(golden_manifest) == pytest.approx(rows[-1][2])


def test_golden_zero_errors(
    golden_manifest: ReelManifest,
    sample_analysis,
    broll_index,
) -> None:
    issues = validate_manifest(golden_manifest, sample_analysis, broll_index)
    errors = [i for i in issues if i.severity == "error"]
    assert errors == []


def test_missing_broll_index(golden_manifest: ReelManifest, sample_analysis) -> None:
    issues = validate_manifest(golden_manifest, sample_analysis, None)
    codes = [i.code for i in issues]
    assert codes.count("ERR_MISSING_BROLL_INDEX") == 1


def test_missing_broll_index_skips_unknown_broll(
    golden_manifest: ReelManifest,
    sample_analysis,
) -> None:
    issues = validate_manifest(golden_manifest, sample_analysis, None)
    assert "ERR_UNKNOWN_BROLL" not in [i.code for i in issues]


def test_err_safe_zone(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["overlays"][0]["rect"] = {"x1": 10, "y1": 300, "x2": 400, "y2": 500}
    bad = ReelManifest.model_validate(data)
    assert any(i.code == "ERR_SAFE_ZONE" for i in validate_manifest(bad, sample_analysis, broll_index))


def test_err_safe_zone_skips_null_rect(
    golden_manifest: ReelManifest,
    sample_analysis,
    broll_index,
) -> None:
    data = _clone_manifest(golden_manifest)
    data["overlays"][2]["rect"] = None
    data["overlays"][2]["start"] = 5.0
    data["overlays"][2]["end"] = 6.0
    manifest = ReelManifest.model_validate(data)
    issues = validate_manifest(manifest, sample_analysis, broll_index)
    assert "ERR_SAFE_ZONE" not in [i.code for i in issues]


def test_err_chin_overlap(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["framing_mode"] = "full_bleed_chin_safe"
    data["overlays"][0]["rect"] = {"x1": 100, "y1": 1100, "x2": 800, "y2": 1300}
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_CHIN_OVERLAP" for i in issues)


def test_err_clutter_cap(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["overlays"].append(
        {
            "type": "flash_card",
            "start": 12.0,
            "end": 13.0,
            "rect": None,
            "text": "Extra card one",
        }
    )
    data["overlays"].append(
        {
            "type": "cta",
            "start": 12.0,
            "end": 13.5,
            "rect": None,
            "handle": "@x",
            "tagline": "y",
        }
    )
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_CLUTTER_CAP" for i in issues)


def test_err_speaker_anchor(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["segments"] = [
        {
            "type": "speaker",
            "source_path": "Raw/a.mp4",
            "start": 0.0,
            "end": 2.0,
            "pip_position": "none",
        },
        {
            "type": "broll",
            "broll_clip_id": "broll_toys",
            "start": 0.0,
            "end": 8.0,
            "pip_position": "bottom_left",
        },
    ]
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_SPEAKER_ANCHOR" for i in issues)


def test_err_consecutive_broll_fail(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["segments"] = [
        {
            "type": "speaker",
            "source_path": "Raw/a.mp4",
            "start": 0.0,
            "end": 8.0,
            "pip_position": "none",
        },
        {
            "type": "broll",
            "broll_clip_id": "broll_toys",
            "start": 0.0,
            "end": 2.0,
            "pip_position": "bottom_left",
        },
        {
            "type": "speaker",
            "source_path": "Raw/a.mp4",
            "start": 8.0,
            "end": 8.5,
            "pip_position": "none",
        },
        {
            "type": "broll",
            "broll_clip_id": "broll_park",
            "start": 0.0,
            "end": 2.0,
            "pip_position": "top_left",
        },
        {
            "type": "speaker",
            "source_path": "Raw/a.mp4",
            "start": 8.5,
            "end": 10.0,
            "pip_position": "none",
            "is_final_outro": True,
        },
    ]
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_CONSECUTIVE_BROLL" for i in issues)


def test_err_trim_bounds_negative_start(
    golden_manifest: ReelManifest,
    sample_analysis,
    broll_index,
) -> None:
    data = _clone_manifest(golden_manifest)
    data["segments"][0]["start"] = -0.2
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_TRIM_BOUNDS" for i in issues)


def test_err_unknown_broll(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["segments"][1]["broll_clip_id"] = "missing_clip"
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_UNKNOWN_BROLL" for i in issues)


def test_err_rewind_budget_count(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["rewinds"].append({"at_sec": 12.0, "duration_sec": 0.2, "sfx": "whoosh"})
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_REWIND_BUDGET" for i in issues)


def test_err_rewind_word_overlap(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["rewinds"] = [{"at_sec": 0.5, "duration_sec": 2.0, "sfx": "whoosh"}]
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_REWIND_BUDGET" for i in issues)


def test_err_flash_word_count(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["overlays"][0]["text"] = "one two three four five six seven"
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_FLASH_WORD_COUNT" for i in issues)


def test_err_outro_split_cta_window(golden_manifest: ReelManifest, sample_analysis, broll_index) -> None:
    data = _clone_manifest(golden_manifest)
    data["cta"]["visible_start_sec"] = 20.0
    bad = ReelManifest.model_validate(data)
    issues = validate_manifest(bad, sample_analysis, broll_index)
    assert any(i.code == "ERR_OUTRO_SPLIT" for i in issues)