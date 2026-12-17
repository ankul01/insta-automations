"""ReelManifest v3.0 Pydantic models and dynamic JSON Schema helpers."""

from __future__ import annotations

import copy
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = Literal["3.0"]

_MODEL_CONFIG = ConfigDict(extra="forbid")


class WordTiming(BaseModel):
    model_config = _MODEL_CONFIG

    word: str
    start: float
    end: float


class PauseWindow(BaseModel):
    model_config = _MODEL_CONFIG

    start: float
    end: float
    duration: float | None = None


class FaceMetrics(BaseModel):
    model_config = _MODEL_CONFIG

    chin_y_p95: float | None = None
    safe_y_min: float = 250.0
    frame_width: int = 1080
    frame_height: int = 1920


class SourceClipInfo(BaseModel):
    model_config = _MODEL_CONFIG

    source_path: str
    duration: float
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    color_transfer: str | None = None
    is_hdr: bool = False


class AnalysisResult(BaseModel):
    model_config = _MODEL_CONFIG

    schema_version: SCHEMA_VERSION
    reel_id: str
    primary_clip: SourceClipInfo
    secondary_clips: list[SourceClipInfo] = Field(default_factory=list)
    words: list[WordTiming] = Field(default_factory=list)
    face: FaceMetrics = Field(default_factory=FaceMetrics)
    pauses: list[PauseWindow] = Field(default_factory=list)
    safe_y_min: float = 250.0
    input_fingerprint: str | None = None


class BrollClipMeta(BaseModel):
    model_config = _MODEL_CONFIG

    clip_id: str | None = None
    source_path: str
    duration: float
    sha256: str | None = None
    filename: str | None = None
    keywords: list[str] = Field(default_factory=list)
    best_start: float = 0.0
    best_end: float | None = None
    cover_score: float = 0.0


class BrollIndex(BaseModel):
    model_config = _MODEL_CONFIG

    schema_version: SCHEMA_VERSION
    clips: dict[str, BrollClipMeta]


class TimelineSegment(BaseModel):
    model_config = _MODEL_CONFIG

    type: Literal["speaker", "broll", "montage_broll", "split_screen"]
    source_path: str | None = None
    broll_clip_id: str | None = None
    secondary_source_path: str | None = None
    secondary_start: float | None = None
    secondary_end: float | None = None
    split_ratio: float = Field(default=0.5, ge=0.3, le=0.7)
    audio_mode: Literal["auto", "primary", "secondary", "mix", "none"] = "auto"
    start: float
    end: float
    j_cut_lead_sec: float = 0.0
    pip_position: Literal["none", "bottom_left", "top_left"] = "none"
    micro_zoom: bool = False
    is_final_outro: bool = False
    speaker_sync_start: float | None = None

    @model_validator(mode="after")
    def _segment_invariants(self) -> TimelineSegment:
        if self.type == "speaker":
            if not self.source_path:
                raise ValueError("speaker segment requires source_path")
            if self.pip_position != "none":
                raise ValueError("speaker segment must have pip_position 'none'")
            if self.broll_clip_id is not None:
                raise ValueError("speaker segment must not set broll_clip_id")
        elif self.type == "split_screen":
            if not self.source_path or not self.secondary_source_path:
                raise ValueError("split_screen segment requires source_path and secondary_source_path")
            if self.secondary_start is None or self.secondary_end is None:
                raise ValueError("split_screen segment requires secondary_start and secondary_end")
            if self.secondary_end <= self.secondary_start:
                raise ValueError("split_screen secondary_end must exceed secondary_start")
            if self.pip_position != "none":
                raise ValueError("split_screen segment must have pip_position 'none'")
            if self.broll_clip_id is not None:
                raise ValueError("split_screen segment must not set broll_clip_id")
        elif self.type in ("broll", "montage_broll") and not self.broll_clip_id:
            raise ValueError(f"{self.type} segment requires broll_clip_id")
        if self.end <= self.start:
            raise ValueError("segment end must be greater than start")
        return self


class OverlayRect(BaseModel):
    model_config = _MODEL_CONFIG

    x1: int
    y1: int
    x2: int
    y2: int

    @model_validator(mode="after")
    def _bounds(self) -> OverlayRect:
        if not (0 <= self.x1 < self.x2 <= 1080):
            raise ValueError("x1/x2 must satisfy 0 <= x1 < x2 <= 1080")
        if not (0 <= self.y1 < self.y2 <= 1920):
            raise ValueError("y1/y2 must satisfy 0 <= y1 < y2 <= 1920")
        return self


class TimedBullet(BaseModel):
    model_config = _MODEL_CONFIG

    text: str
    start: float
    end: float


class FlashCardOverlay(BaseModel):
    model_config = _MODEL_CONFIG

    type: Literal["flash_card"] = "flash_card"
    start: float
    end: float
    rect: OverlayRect | None = None
    text: str


class InfoCardOverlay(BaseModel):
    model_config = _MODEL_CONFIG

    type: Literal["info_card"] = "info_card"
    start: float
    end: float
    rect: OverlayRect | None = None
    title: str
    bullets: list[TimedBullet]
    style: Literal["floating", "fullscreen_list"] = "floating"
    cumulative_bullets: bool = False


class NarrativeCaption(BaseModel):
    model_config = _MODEL_CONFIG

    text: str
    start: float
    end: float


class CtaOverlay(BaseModel):
    model_config = _MODEL_CONFIG

    type: Literal["cta"] = "cta"
    start: float
    end: float
    rect: OverlayRect | None = None
    handle: str
    tagline: str


OverlayItem = Annotated[
    FlashCardOverlay | InfoCardOverlay | CtaOverlay,
    Field(discriminator="type"),
]


class RewindCue(BaseModel):
    model_config = _MODEL_CONFIG

    at_sec: float
    duration_sec: float
    sfx: Literal["whoosh"] = "whoosh"


class SfxCue(BaseModel):
    model_config = _MODEL_CONFIG

    at_sec: float
    kind: Literal["whoosh", "pop"]
    gain_db: float = -16.0


class CtaSpec(BaseModel):
    """CTA visibility on the output timeline.

    When visible_start_sec is None, validate_manifest resolves start from the last cta overlay,
    then falls back to reel_end - 3.0 seconds.
    """

    model_config = _MODEL_CONFIG

    handle: str
    tagline: str
    fade_in_sec: float = 0.2
    visible_start_sec: float | None = None


class CoverSpec(BaseModel):
    model_config = _MODEL_CONFIG

    source_path: str
    timestamp_sec: float
    title: str


class CaptionHighlight(BaseModel):
    model_config = _MODEL_CONFIG

    text: str
    start: float
    end: float


class ReelManifest(BaseModel):
    model_config = _MODEL_CONFIG

    schema_version: SCHEMA_VERSION
    reel_id: str
    framing_mode: Literal["full_bleed_chin_safe", "standard_safe", "framed_4x3_top_header"]
    top_header_text: str
    hook_badge_text: str
    segments: list[TimelineSegment]
    overlays: list[FlashCardOverlay | InfoCardOverlay | CtaOverlay] = Field(default_factory=list)
    narrative_captions: list[NarrativeCaption] = Field(default_factory=list)
    caption_highlights: list[CaptionHighlight] = Field(default_factory=list)
    rewinds: list[RewindCue] = Field(default_factory=list)
    sfx_cues: list[SfxCue] = Field(default_factory=list)
    cta: CtaSpec | None = None
    cover_frame: CoverSpec | None = None

    @field_validator("hook_badge_text")
    @classmethod
    def _hook_badge_word_limit(cls, value: str) -> str:
        if len(value.split()) > 5:
            raise ValueError("hook_badge_text must be at most 5 words")
        return value


def build_dynamic_manifest_schema(broll_index: BrollIndex) -> dict[str, Any]:
    """Return ReelManifest JSON Schema with broll_clip_id enum injected on the string branch."""
    schema = copy.deepcopy(ReelManifest.model_json_schema(mode="validation"))
    clip_ids = sorted(broll_index.clips.keys())
    if not clip_ids:
        clip_ids = ["__no_clips__"]

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "broll_clip_id" and isinstance(value, dict):
                    _inject_enum(value, clip_ids)
                else:
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    def _inject_enum(prop_schema: dict[str, Any], ids: list[str]) -> None:
        if "anyOf" in prop_schema:
            for branch in prop_schema["anyOf"]:
                if isinstance(branch, dict) and branch.get("type") == "string":
                    branch["enum"] = list(ids)
        elif prop_schema.get("type") == "string":
            prop_schema["enum"] = list(ids)

    _walk(schema)
    return schema