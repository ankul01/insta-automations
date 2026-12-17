"""Guardrail validation for ReelManifest v3.0.

Segment trim fields (start/end) are **source-clip** times. Overlays, rewinds, sfx, and
_reel_duration use the **output (reel) timeline**: cumulative durations of segments in order.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from reel_factory.schema import (
    AnalysisResult,
    BrollIndex,
    OverlayItem,
    ReelManifest,
    SourceClipInfo,
    TimelineSegment,
)

TRIM_TOLERANCE_SEC = 0.05

_CLUTTER_TYPES = frozenset({"flash_card", "info_card", "cta"})


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: Literal["error", "warning"]
    message: str
    field: str | None = None


def _all_source_clips(analysis: AnalysisResult) -> list[SourceClipInfo]:
    return [analysis.primary_clip, *analysis.secondary_clips]


def _resolve_source_clip(
    path_str: str | None,
    analysis: AnalysisResult,
) -> SourceClipInfo | None:
    if not path_str:
        return analysis.primary_clip
    target_name = Path(path_str).name
    for clip in _all_source_clips(analysis):
        if clip.source_path == path_str or Path(clip.source_path).name == target_name:
            return clip
    return None


def _segment_source_duration(
    segment: TimelineSegment,
    analysis: AnalysisResult,
    broll_index: BrollIndex | None,
) -> float:
    if segment.type == "speaker":
        clip = _resolve_source_clip(segment.source_path, analysis)
        return clip.duration if clip else analysis.primary_clip.duration
    if segment.type == "split_screen":
        clip = _resolve_source_clip(segment.source_path, analysis)
        return clip.duration if clip else 0.0
    if broll_index is None or not segment.broll_clip_id:
        return 0.0
    clip = broll_index.clips.get(segment.broll_clip_id)
    return clip.duration if clip else 0.0


def _split_screen_secondary_duration(
    segment: TimelineSegment,
    analysis: AnalysisResult,
) -> float:
    clip = _resolve_source_clip(segment.secondary_source_path, analysis)
    return clip.duration if clip else 0.0


def _output_timeline(
    segments: list[TimelineSegment],
) -> list[tuple[TimelineSegment, float, float]]:
    rows: list[tuple[TimelineSegment, float, float]] = []
    out_cursor = 0.0
    for seg in segments:
        duration = seg.end - seg.start
        out_start = out_cursor
        out_end = out_cursor + duration
        rows.append((seg, out_start, out_end))
        out_cursor = out_end
    return rows


def _reel_duration(manifest: ReelManifest) -> float:
    if not manifest.segments:
        return 0.0
    timeline = _output_timeline(manifest.segments)
    return timeline[-1][2]


def _overlays_active_at(t: float, manifest: ReelManifest) -> list[OverlayItem]:
    active: list[OverlayItem] = []
    for overlay in manifest.overlays:
        if overlay.start <= t < overlay.end:
            active.append(overlay)
    return active


def _resolve_cta_start(manifest: ReelManifest) -> float:
    if manifest.cta is not None and manifest.cta.visible_start_sec is not None:
        return manifest.cta.visible_start_sec
    cta_overlays = [o for o in manifest.overlays if o.type == "cta"]
    if cta_overlays:
        return max(o.start for o in cta_overlays)
    return _reel_duration(manifest) - 3.0


def _output_to_source_in_speaker_segment(
    seg: TimelineSegment,
    out_start: float,
    out_time: float,
) -> float:
    return seg.start + (out_time - out_start)


def _sort_issues(issues: list[ValidationIssue]) -> list[ValidationIssue]:
    return sorted(issues, key=lambda i: (i.code, i.field or ""))


def validate_manifest(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    broll_index: BrollIndex | None = None,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    has_broll_segments = any(s.type in {"broll", "montage_broll"} for s in manifest.segments)
    skip_broll_rules = False
    if broll_index is None and has_broll_segments:
        issues.append(
            ValidationIssue(
                code="ERR_MISSING_BROLL_INDEX",
                severity="error",
                message="b-roll segments present but no broll index was provided",
                field="broll_index",
            )
        )
        skip_broll_rules = True

    for idx, overlay in enumerate(manifest.overlays):
        rect = overlay.rect
        if rect is None:
            if overlay.type == "info_card" and overlay.style == "fullscreen_list":
                continue
            continue
        prefix = f"overlays[{idx}].rect"
        if rect.y1 < 250 or rect.y2 > 1480 or rect.x1 < 60:
            issues.append(
                ValidationIssue(
                    code="ERR_SAFE_ZONE",
                    severity="error",
                    message="overlay rect violates Instagram safe zone margins",
                    field=prefix,
                )
            )
        elif rect.y2 >= 900 and rect.x2 > 900:
            issues.append(
                ValidationIssue(
                    code="ERR_SAFE_ZONE",
                    severity="error",
                    message="lower-half overlay extends past x2 safe bound",
                    field=prefix,
                )
            )

        if (
            manifest.framing_mode == "full_bleed_chin_safe"
            and analysis.face.chin_y_p95 is not None
            and rect.y2 >= 900
            and rect.y1 < analysis.face.chin_y_p95 + 40
        ):
            issues.append(
                ValidationIssue(
                    code="ERR_CHIN_OVERLAP",
                    severity="error",
                    message="overlay overlaps chin safe region",
                    field=prefix,
                )
            )

    sample_times: set[float] = {_reel_duration(manifest)}
    for overlay in manifest.overlays:
        sample_times.add(overlay.start)
        sample_times.add(overlay.end)
    for t in sorted(sample_times):
        active = [
            o for o in _overlays_active_at(t, manifest) if o.type in _CLUTTER_TYPES
        ]
        if len(active) > 2:
            issues.append(
                ValidationIssue(
                    code="ERR_CLUTTER_CAP",
                    severity="error",
                    message=f"more than two clutter overlays active at output t={t:.3f}",
                    field="overlays",
                )
            )
            break

    timeline = _output_timeline(manifest.segments)
    total = _reel_duration(manifest)
    if total > 0:
        speaker_runtime = sum(
            out_end - out_start
            for seg, out_start, out_end in timeline
            if seg.type == "speaker"
        )
        montage_runtime = sum(
            out_end - out_start
            for seg, out_start, out_end in timeline
            if seg.type in {"montage_broll", "split_screen"}
        )
        skip_speaker_anchor = bool(manifest.narrative_captions) or (
            speaker_runtime / total < 0.55 and montage_runtime / total >= 0.45
        )
        if not skip_speaker_anchor and speaker_runtime / total < 0.55:
            issues.append(
                ValidationIssue(
                    code="ERR_SPEAKER_ANCHOR",
                    severity="error",
                    message="speaker segments account for less than 55% of reel duration",
                    field="segments",
                )
            )

    accumulated_speaker = 0.0
    prev_broll = False
    for seg, out_start, out_end in timeline:
        if seg.type == "montage_broll":
            accumulated_speaker = 0.0
            prev_broll = False
        elif seg.type in {"speaker", "split_screen"}:
            accumulated_speaker += out_end - out_start
        elif seg.type == "broll":
            if prev_broll and accumulated_speaker < 1.2:
                issues.append(
                    ValidationIssue(
                        code="ERR_CONSECUTIVE_BROLL",
                        severity="error",
                        message="insufficient speaker gap between consecutive b-roll cuts",
                        field="segments",
                    )
                )
            accumulated_speaker = 0.0
            prev_broll = True

    for idx, seg in enumerate(manifest.segments):
        source_dur = _segment_source_duration(seg, analysis, broll_index)
        field = f"segments[{idx}]"
        if seg.start < -TRIM_TOLERANCE_SEC:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIM_BOUNDS",
                    severity="error",
                    message="segment start before zero",
                    field=field,
                )
            )
        if seg.end <= seg.start:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIM_BOUNDS",
                    severity="error",
                    message="segment end must exceed start",
                    field=field,
                )
            )
        if (
            seg.type in {"speaker", "split_screen"}
            or (not skip_broll_rules and seg.type in {"broll", "montage_broll"})
        ) and source_dur > 0 and seg.end > source_dur + TRIM_TOLERANCE_SEC:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIM_BOUNDS",
                    severity="error",
                    message="segment end beyond source duration",
                    field=field,
                )
            )
        if seg.type == "split_screen":
            sec_dur = _split_screen_secondary_duration(seg, analysis)
            sec_end = seg.secondary_end if seg.secondary_end is not None else 0.0
            sec_start = seg.secondary_start if seg.secondary_start is not None else 0.0
            if sec_start < -TRIM_TOLERANCE_SEC:
                issues.append(
                    ValidationIssue(
                        code="ERR_TRIM_BOUNDS",
                        severity="error",
                        message="secondary trim start before zero",
                        field=field,
                    )
                )
            if sec_dur > 0 and sec_end > sec_dur + TRIM_TOLERANCE_SEC:
                issues.append(
                    ValidationIssue(
                        code="ERR_TRIM_BOUNDS",
                        severity="error",
                        message="secondary trim end beyond source duration",
                        field=field,
                    )
                )
            if _resolve_source_clip(seg.secondary_source_path, analysis) is None:
                issues.append(
                    ValidationIssue(
                        code="ERR_TRIM_BOUNDS",
                        severity="error",
                        message="unknown secondary_source_path",
                        field=f"{field}.secondary_source_path",
                    )
                )

    for nc_idx, cap in enumerate(manifest.narrative_captions):
        nc_field = f"narrative_captions[{nc_idx}]"
        if cap.end <= cap.start:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIM_BOUNDS",
                    severity="error",
                    message="narrative caption end must exceed start",
                    field=nc_field,
                )
            )
        if len(cap.text.split()) > 8:
            issues.append(
                ValidationIssue(
                    code="WARN_CAPTION_WORD_COUNT",
                    severity="warning",
                    message="narrative caption exceeds eight words",
                    field=f"{nc_field}.text",
                )
            )

    for i, cap_a in enumerate(manifest.narrative_captions):
        for cap_b in manifest.narrative_captions[i + 1 :]:
            if cap_a.start < cap_b.end and cap_b.start < cap_a.end:
                issues.append(
                    ValidationIssue(
                        code="ERR_NARRATIVE_OVERLAP",
                        severity="error",
                        message="overlapping narrative_captions intervals",
                        field="narrative_captions",
                    )
                )
                break
        if any(i.code == "ERR_NARRATIVE_OVERLAP" for i in issues):
            break

    if not skip_broll_rules and broll_index is not None:
        for idx, seg in enumerate(manifest.segments):
            if (
                seg.type in {"broll", "montage_broll"}
                and seg.broll_clip_id
                and seg.broll_clip_id not in broll_index.clips
            ):
                issues.append(
                    ValidationIssue(
                        code="ERR_UNKNOWN_BROLL",
                        severity="error",
                        message=f"unknown broll_clip_id {seg.broll_clip_id!r}",
                        field=f"segments[{idx}].broll_clip_id",
                    )
                )

    if len(manifest.rewinds) > 3:
        issues.append(
            ValidationIssue(
                code="ERR_REWIND_BUDGET",
                severity="error",
                message="more than three rewind cues",
                field="rewinds",
            )
        )
    else:
        for rw_idx, rewind in enumerate(manifest.rewinds):
            rw_start = rewind.at_sec
            rw_end = rewind.at_sec + rewind.duration_sec
            for seg, out_start, out_end in timeline:
                if seg.type != "speaker":
                    continue
                overlap_start = max(rw_start, out_start)
                overlap_end = min(rw_end, out_end)
                if overlap_start >= overlap_end:
                    continue
                src_start = _output_to_source_in_speaker_segment(seg, out_start, overlap_start)
                src_end = _output_to_source_in_speaker_segment(seg, out_start, overlap_end)
                for word in analysis.words:
                    if word.start < src_end and word.end > src_start:
                        issues.append(
                            ValidationIssue(
                                code="ERR_REWIND_BUDGET",
                                severity="error",
                                message="rewind overlaps spoken words in speaker segment",
                                field=f"rewinds[{rw_idx}]",
                            )
                        )
                        break

    for idx, overlay in enumerate(manifest.overlays):
        if overlay.type == "flash_card" and len(overlay.text.split()) > 6:
            issues.append(
                ValidationIssue(
                    code="ERR_FLASH_WORD_COUNT",
                    severity="error",
                    message="flash_card text exceeds six words",
                    field=f"overlays[{idx}].text",
                )
            )

    if manifest.segments:
        final_seg, final_out_start, final_out_end = timeline[-1]
        cta_start = _resolve_cta_start(manifest)
        cta_end = _reel_duration(manifest)
        if final_seg.type != "speaker" or not final_seg.is_final_outro:
            issues.append(
                ValidationIssue(
                    code="ERR_OUTRO_SPLIT",
                    severity="error",
                    message="final segment must be speaker with is_final_outro",
                    field="segments",
                )
            )
        elif cta_start < final_out_start - TRIM_TOLERANCE_SEC or cta_end > final_out_end + TRIM_TOLERANCE_SEC:
            issues.append(
                ValidationIssue(
                    code="ERR_OUTRO_SPLIT",
                    severity="error",
                    message="CTA output window outside final segment output window",
                    field="cta",
                )
            )

    for idx, seg in enumerate(manifest.segments):
        if seg.speaker_sync_start is not None and seg.speaker_sync_start > analysis.primary_clip.duration + TRIM_TOLERANCE_SEC:
            issues.append(
                ValidationIssue(
                    code="WARN_SPEAKER_SYNC",
                    severity="warning",
                    message="speaker_sync_start exceeds primary clip duration",
                    field=f"segments[{idx}].speaker_sync_start",
                )
            )

    return _sort_issues(issues)


output_timeline = _output_timeline
reel_duration = _reel_duration
resolve_cta_start = _resolve_cta_start
output_to_source_in_speaker_segment = _output_to_source_in_speaker_segment


def source_to_output_in_speaker_segment(
    seg: TimelineSegment,
    out_start: float,
    source_time: float,
) -> float:
    return out_start + (source_time - seg.start)