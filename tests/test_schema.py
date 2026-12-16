"""Pydantic schema and dynamic JSON Schema tests."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from reel_factory.schema import (
    BrollIndex,
    OverlayRect,
    ReelManifest,
    TimelineSegment,
    build_dynamic_manifest_schema,
)


def test_golden_manifest_parses(golden_manifest: ReelManifest) -> None:
    assert golden_manifest.schema_version == "3.0"
    assert len(golden_manifest.segments) >= 3


def test_rejects_extra_keys(golden_manifest: ReelManifest) -> None:
    data = golden_manifest.model_dump(mode="json")
    data["unexpected"] = True
    with pytest.raises(ValidationError):
        ReelManifest.model_validate(data)


def test_hook_badge_six_words_rejected(golden_manifest: ReelManifest) -> None:
    data = golden_manifest.model_dump(mode="json")
    data["hook_badge_text"] = "one two three four five six"
    with pytest.raises(ValidationError):
        ReelManifest.model_validate(data)


def test_overlay_rect_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        OverlayRect(x1=100, y1=500, x2=50, y2=800)


def test_speaker_non_none_pip_rejected() -> None:
    with pytest.raises(ValidationError):
        TimelineSegment(
            type="speaker",
            source_path="Raw/a.mp4",
            start=0.0,
            end=1.0,
            pip_position="bottom_left",
        )


def test_seven_word_flash_card_parses(golden_manifest: ReelManifest) -> None:
    data = golden_manifest.model_dump(mode="json")
    data["overlays"][0]["text"] = "one two three four five six seven"
    parsed = ReelManifest.model_validate(data)
    assert len(parsed.overlays[0].text.split()) == 7


def test_dynamic_schema_anyof_enum_preserves_null(broll_index: BrollIndex) -> None:
    schema = build_dynamic_manifest_schema(broll_index)
    expected = sorted(broll_index.clips.keys())

    def _find_broll_props(node: object) -> list[dict]:
        found: list[dict] = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "broll_clip_id" and isinstance(value, dict):
                    found.append(value)
                else:
                    found.extend(_find_broll_props(value))
        elif isinstance(node, list):
            for item in node:
                found.extend(_find_broll_props(item))
        return found

    props = _find_broll_props(schema)
    assert props, "expected broll_clip_id in schema"
    for prop in props:
        assert "anyOf" in prop
        branches = {b.get("type"): b for b in prop["anyOf"] if isinstance(b, dict)}
        assert "null" in branches
        assert branches["string"]["enum"] == expected


def test_dynamic_schema_empty_index_placeholder() -> None:
    empty = BrollIndex(schema_version="3.0", clips={})
    schema = build_dynamic_manifest_schema(empty)
    props = schema["$defs"]["TimelineSegment"]["properties"]["broll_clip_id"]
    string_branch = next(b for b in props["anyOf"] if b.get("type") == "string")
    assert string_branch["enum"] == ["__no_clips__"]


def test_build_dynamic_schema_does_not_mutate_cached_schema(broll_index: BrollIndex) -> None:
    before = copy.deepcopy(ReelManifest.model_json_schema(mode="validation"))
    build_dynamic_manifest_schema(broll_index)
    after = ReelManifest.model_json_schema(mode="validation")
    assert before == after