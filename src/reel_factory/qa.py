"""Automated visual QA: IG safe-zone collision detection and contact-sheet artifacts."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

from reel_factory import cards
from reel_factory.schema import (
    AnalysisResult,
    OverlayRect,
    ReelManifest,
    TimelineSegment,
)
from reel_factory.validator import (
    _output_timeline,
    _reel_duration,
    _resolve_cta_start,
)

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
PREVIEW_WIDTH = 540
PREVIEW_HEIGHT = 960
IG_TOP_DEAD_Y = 250
IG_BOTTOM_DEAD_Y = 1480
IG_LEFT_DEAD_X = 60
IG_RAIL_DEAD_X = 900
IG_RAIL_DEAD_Y = 900
CHIN_BUFFER_PX = 40
ALPHA_VIOLATION_THRESHOLD = 128
SCALE_X = PREVIEW_WIDTH / CANVAS_WIDTH
SCALE_Y = PREVIEW_HEIGHT / CANVAS_HEIGHT

QA_STRIP_LABELS: tuple[str, ...] = (
    "hook",
    "caption",
    "broll_pip",
    "info_card",
    "cta",
    "cover",
)
QA_GRID_ROWS: tuple[tuple[str, ...], ...] = (
    ("hook", "caption", "broll_pip"),
    ("info_card", "cta", "cover"),
)

FFMPEG_FRAME_TIMEOUT_SEC = 30
PROBE_TIMEOUT_SEC = 30
LABEL_BAR_HEIGHT = 36


class QaRuntimeError(RuntimeError):
    """QA pipeline failure (ffmpeg, I/O)."""


class QaViolation(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class QaReport(BaseModel):
    passed: bool
    violations: list[QaViolation]
    qa_strip_path: Path
    qa_ig_mask_path: Path
    frames: dict[str, float]


def report_passed(violations: list[QaViolation]) -> bool:
    return not any(v.severity == "error" for v in violations)


def _scale_y_to_preview(y: float) -> int:
    return round(y * SCALE_Y)


def _scale_x_to_preview(x: float) -> int:
    return round(x * SCALE_X)


def _scale_rect_to_preview(rect: OverlayRect) -> tuple[int, int, int, int]:
    return (
        _scale_x_to_preview(rect.x1),
        _scale_y_to_preview(rect.y1),
        _scale_x_to_preview(rect.x2),
        _scale_y_to_preview(rect.y2),
    )


def _pip_rect_for_segment(segment: TimelineSegment) -> OverlayRect | None:
    if segment.pip_position in {"bottom_left", "top_left"}:
        return cards.get_pip_rect(segment.pip_position)
    return None


def _caption_highlight_texts(manifest: ReelManifest) -> set[str]:
    texts: set[str] = set()
    for item in manifest.caption_highlights:
        if isinstance(item, str):
            texts.add(item.lower())
        else:
            texts.add(item.text.lower())
    return texts


def _build_ig_dead_zone_mask(width: int, height: int) -> np.ndarray:
    mask = np.zeros((height, width), dtype=bool)
    top_y = _scale_y_to_preview(IG_TOP_DEAD_Y)
    bottom_y = _scale_y_to_preview(IG_BOTTOM_DEAD_Y)
    left_x = _scale_x_to_preview(IG_LEFT_DEAD_X)
    rail_x = _scale_x_to_preview(IG_RAIL_DEAD_X)
    rail_y = _scale_y_to_preview(IG_RAIL_DEAD_Y)

    mask[:top_y, :] = True
    if bottom_y < height:
        mask[bottom_y + 1 :, :] = True
    mask[:, :left_x] = True
    rail_region = np.zeros((height, width), dtype=bool)
    rail_region[rail_y:, rail_x + 1 :] = True
    return mask | rail_region


def _build_chin_mask(
    width: int,
    height: int,
    chin_y_p95: float | None,
    framing_mode: str,
) -> np.ndarray | None:
    if framing_mode != "full_bleed_chin_safe" or chin_y_p95 is None:
        return None
    chin_line = _scale_y_to_preview(chin_y_p95 + CHIN_BUFFER_PX)
    lower_half = _scale_y_to_preview(900)
    forbidden = np.zeros((height, width), dtype=bool)
    if chin_line > lower_half:
        forbidden[lower_half:chin_line, :] = True
    return forbidden


def _rect_violates_ig_zones(rect: OverlayRect) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    if rect.y1 < IG_TOP_DEAD_Y:
        hits.append(("QA_IG_TOP", "overlay encroaches top IG UI dead zone"))
    if rect.y2 > IG_BOTTOM_DEAD_Y:
        hits.append(("QA_IG_BOTTOM", "overlay encroaches bottom IG UI dead zone"))
    if rect.x1 < IG_LEFT_DEAD_X:
        hits.append(("QA_IG_LEFT", "overlay encroaches left IG UI dead zone"))
    if rect.y2 >= IG_RAIL_DEAD_X and rect.x2 > IG_RAIL_DEAD_X:
        hits.append(("QA_IG_RAIL", "overlay encroaches right engagement rail dead zone"))
    return hits


def _overlay_active_during_speaker(
    overlay_start: float,
    overlay_end: float,
    manifest: ReelManifest,
) -> bool:
    for seg, out_start, out_end in _output_timeline(manifest.segments):
        if seg.type != "speaker":
            continue
        if overlay_start < out_end and overlay_end > out_start:
            return True
    return False


def _chin_rect_violation(rect: OverlayRect, chin_y_p95: float) -> bool:
    if rect.y2 < 900:
        return False
    return rect.y1 < chin_y_p95 + CHIN_BUFFER_PX


def _flash_card_at_time(t: float, manifest: ReelManifest) -> bool:
    for overlay in manifest.overlays:
        if overlay.type == "flash_card" and overlay.start <= t < overlay.end:
            return True
    return False


def _fullscreen_list_at_time(t: float, manifest: ReelManifest) -> bool:
    for overlay in manifest.overlays:
        if (
            overlay.type == "info_card"
            and overlay.style == "fullscreen_list"
            and overlay.start <= t < overlay.end
        ):
            return True
    return False


def _speaker_at_time(t: float, manifest: ReelManifest) -> bool:
    for seg, out_start, out_end in _output_timeline(manifest.segments):
        if seg.type == "speaker" and out_start <= t < out_end:
            return True
    return False


def _caption_timestamp(manifest: ReelManifest, analysis: AnalysisResult) -> float:
    duration = _reel_duration(manifest)
    highlight_texts = _caption_highlight_texts(manifest)
    fallback: float | None = None
    for seg, out_start, out_end in _output_timeline(manifest.segments):
        if seg.type != "speaker":
            continue
        for word in analysis.words:
            if word.end <= seg.start or word.start >= seg.end:
                continue
            mid_src = (word.start + word.end) / 2.0
            out_t = out_start + (mid_src - seg.start)
            out_t = min(max(out_t, out_start), out_end)
            if fallback is None:
                fallback = out_t
            if word.word.lower() in highlight_texts:
                return out_t
    if fallback is not None:
        return fallback
    if manifest.narrative_captions:
        cap = manifest.narrative_captions[0]
        return (cap.start + cap.end) / 2.0
    return min(2.0, duration * 0.25) if duration > 0 else 0.0


def qa_frame_timestamps(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    cover_path: Path | None = None,
) -> dict[str, float]:
    duration = _reel_duration(manifest)
    frames: dict[str, float] = {}

    if duration <= 0:
        for label in QA_STRIP_LABELS:
            frames[label] = 0.0
        return frames

    timeline = _output_timeline(manifest.segments)
    first_out_start = timeline[0][1] if timeline else 0.0
    frames["hook"] = min(1.0, max(0.25, duration * 0.05))
    if timeline:
        frames["hook"] = min(frames["hook"], max(first_out_start + 0.25, 0.25))

    frames["caption"] = _caption_timestamp(manifest, analysis)

    pip_mid: float | None = None
    for seg, out_start, out_end in timeline:
        if seg.type in {"broll", "montage_broll"} and seg.pip_position != "none":
            pip_mid = (out_start + out_end) / 2.0
            break
    frames["broll_pip"] = pip_mid if pip_mid is not None else duration / 2.0

    info_mid: float | None = None
    for overlay in manifest.overlays:
        if overlay.type == "info_card":
            info_mid = (overlay.start + overlay.end) / 2.0
            break
    frames["info_card"] = info_mid if info_mid is not None else duration / 2.0

    cta_start = _resolve_cta_start(manifest)
    frames["cta"] = (cta_start + duration) / 2.0

    if cover_path is not None:
        frames["cover"] = 0.0
    elif manifest.cover_frame is not None:
        frames["cover"] = min(max(manifest.cover_frame.timestamp_sec, 0.0), duration)
    else:
        frames["cover"] = duration / 2.0

    return frames


def _probe_video_duration(video_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-hide_banner",
        "-loglevel",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise QaRuntimeError("video probe failed") from exc
    if proc.returncode != 0:
        raise QaRuntimeError("video probe failed")
    try:
        return max(0.0, float((proc.stdout or "").strip()))
    except ValueError as exc:
        raise QaRuntimeError("video probe failed") from exc


def _clamp_timestamps_for_video(
    timestamps: dict[str, float],
    *,
    reel_duration: float,
    video_duration: float,
) -> dict[str, float]:
    max_t = max(0.0, min(reel_duration, video_duration) - 0.05)
    return {label: min(max(0.0, t), max_t) for label, t in timestamps.items()}


def _extract_frame_ffmpeg(video_path: Path, t: float, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{t:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(dest),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=FFMPEG_FRAME_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise QaRuntimeError("frame extraction failed") from exc
    if proc.returncode != 0 or not dest.is_file():
        raise QaRuntimeError("frame extraction failed")


def _load_cover_preview(cover_path: Path) -> Image.Image:
    with Image.open(cover_path) as img:
        rgb = img.convert("RGB")
    return rgb.resize((PREVIEW_WIDTH, PREVIEW_HEIGHT), Image.Resampling.LANCZOS)


def _sample_frames(
    video_path: Path,
    timestamps: dict[str, float],
    *,
    cover_path: Path | None,
    tmp_dir: Path,
) -> dict[str, Image.Image]:
    cells: dict[str, Image.Image] = {}
    for label in QA_STRIP_LABELS:
        if label == "cover" and cover_path is not None and cover_path.is_file():
            cells[label] = _load_cover_preview(cover_path)
            continue
        t = timestamps[label]
        still = tmp_dir / f"{label}.jpg"
        _extract_frame_ffmpeg(video_path, t, still)
        with Image.open(still) as raw:
            frame = raw.convert("RGB")
        if frame.size != (PREVIEW_WIDTH, PREVIEW_HEIGHT):
            frame = frame.resize((PREVIEW_WIDTH, PREVIEW_HEIGHT), Image.Resampling.LANCZOS)
        cells[label] = frame
    return cells


def _labeled_cell(base: Image.Image, label: str) -> Image.Image:
    cell = base.copy()
    draw = ImageDraw.Draw(cell)
    bar_top = PREVIEW_HEIGHT - LABEL_BAR_HEIGHT
    draw.rectangle([(0, bar_top), (PREVIEW_WIDTH, PREVIEW_HEIGHT)], fill=(0, 0, 0))
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    draw.text((8, bar_top + 8), label, fill=(255, 255, 255), font=font)
    return cell


def _build_contact_sheet(cells: dict[str, Image.Image]) -> Image.Image:
    sheet = Image.new("RGB", (PREVIEW_WIDTH * 3, PREVIEW_HEIGHT * 2))
    for row_idx, row_labels in enumerate(QA_GRID_ROWS):
        for col_idx, label in enumerate(row_labels):
            cell = _labeled_cell(cells[label], label)
            sheet.paste(cell, (col_idx * PREVIEW_WIDTH, row_idx * PREVIEW_HEIGHT))
    return sheet


def _draw_dead_zones_on_cell(
    cell: Image.Image,
    chin_y_p95: float | None,
    framing_mode: str,
) -> Image.Image:
    base = cell.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    top_y = _scale_y_to_preview(IG_TOP_DEAD_Y)
    bottom_y = _scale_y_to_preview(IG_BOTTOM_DEAD_Y)
    left_x = _scale_x_to_preview(IG_LEFT_DEAD_X)
    rail_x = _scale_x_to_preview(IG_RAIL_DEAD_X)
    rail_y = _scale_y_to_preview(IG_RAIL_DEAD_Y)
    red = (255, 0, 0, 90)

    draw.rectangle([(0, 0), (PREVIEW_WIDTH, top_y)], fill=red)
    if bottom_y < PREVIEW_HEIGHT:
        draw.rectangle([(0, bottom_y + 1), (PREVIEW_WIDTH, PREVIEW_HEIGHT)], fill=red)
    draw.rectangle([(0, 0), (left_x, PREVIEW_HEIGHT)], fill=red)
    draw.rectangle([(rail_x + 1, rail_y), (PREVIEW_WIDTH, PREVIEW_HEIGHT)], fill=red)

    if framing_mode == "full_bleed_chin_safe" and chin_y_p95 is not None:
        chin_y = _scale_y_to_preview(chin_y_p95 + CHIN_BUFFER_PX)
        draw.line([(0, chin_y), (PREVIEW_WIDTH, chin_y)], fill=(0, 255, 0, 220), width=2)

    return Image.alpha_composite(base, overlay).convert("RGB")


def _build_ig_mask_sheet(
    cells: dict[str, Image.Image],
    *,
    chin_y_p95: float | None,
    framing_mode: str,
) -> Image.Image:
    sheet = Image.new("RGB", (PREVIEW_WIDTH * 3, PREVIEW_HEIGHT * 2))
    for row_idx, row_labels in enumerate(QA_GRID_ROWS):
        for col_idx, label in enumerate(row_labels):
            masked = _draw_dead_zones_on_cell(cells[label], chin_y_p95, framing_mode)
            sheet.paste(masked, (col_idx * PREVIEW_WIDTH, row_idx * PREVIEW_HEIGHT))
    return sheet


def _alpha_mask_violations(
    mask_path: Path,
    chin_mask: np.ndarray | None,
    *,
    label: str,
) -> list[QaViolation]:
    with Image.open(mask_path) as raw:
        gray = raw.convert("L")
        if gray.size != (PREVIEW_WIDTH, PREVIEW_HEIGHT):
            gray = gray.resize((PREVIEW_WIDTH, PREVIEW_HEIGHT), Image.Resampling.NEAREST)
        arr = np.array(gray)
    violations: list[QaViolation] = []
    opaque = arr >= ALPHA_VIOLATION_THRESHOLD
    top_y = _scale_y_to_preview(IG_TOP_DEAD_Y)
    bottom_y = _scale_y_to_preview(IG_BOTTOM_DEAD_Y)
    left_x = _scale_x_to_preview(IG_LEFT_DEAD_X)
    rail_x = _scale_x_to_preview(IG_RAIL_DEAD_X)
    rail_y = _scale_y_to_preview(IG_RAIL_DEAD_Y)
    h, _w = arr.shape
    top_band = opaque.copy()
    top_band[top_y:, :] = False
    bottom_band = opaque.copy()
    if bottom_y + 1 < h:
        bottom_band[: bottom_y + 1, :] = False
    else:
        bottom_band[:, :] = False
    left_band = opaque.copy()
    left_band[:, left_x:] = False
    rail_band = opaque.copy()
    rail_band[:, : rail_x + 1] = False
    rail_band[:rail_y, :] = False
    checks = (
        ("QA_IG_TOP", top_band),
        ("QA_IG_BOTTOM", bottom_band),
        ("QA_IG_LEFT", left_band),
        ("QA_IG_RAIL", rail_band),
    )
    for code, band in checks:
        if band.any():
            ys, xs = np.where(band)
            violations.append(
                QaViolation(
                    code=code,
                    severity="error",
                    message=f"overlay alpha mask ({label}) violates IG dead zone ({code})",
                    details={
                        "frame": label,
                        "pixel_count": int(band.sum()),
                        "x": int(xs.min()),
                        "y": int(ys.min()),
                    },
                )
            )
    if chin_mask is not None:
        chin_hit = (arr >= ALPHA_VIOLATION_THRESHOLD) & chin_mask
        if chin_hit.any():
            violations.append(
                QaViolation(
                    code="QA_CHIN",
                    severity="error",
                    message=f"overlay alpha mask ({label}) violates chin safe guideline",
                    details={"frame": label, "pixel_count": int(chin_hit.sum())},
                )
            )
    return violations


def _check_collisions(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    timestamps: dict[str, float],
    overlay_mask_dir: Path | None,
) -> list[QaViolation]:
    violations: list[QaViolation] = []
    chin_mask_full = _build_chin_mask(
        PREVIEW_WIDTH,
        PREVIEW_HEIGHT,
        analysis.face.chin_y_p95,
        manifest.framing_mode,
    )

    for idx, overlay in enumerate(manifest.overlays):
        rect = overlay.rect
        if rect is None:
            if overlay.type == "info_card" and overlay.style == "fullscreen_list":
                continue
            continue
        for code, msg in _rect_violates_ig_zones(rect):
            violations.append(
                QaViolation(
                    code=code,
                    severity="error",
                    message=f"{msg} (overlay {overlay.type} #{idx})",
                    details={"rect": rect.model_dump(), "overlay_type": overlay.type},
                )
            )
        if (
            manifest.framing_mode == "full_bleed_chin_safe"
            and analysis.face.chin_y_p95 is not None
            and overlay.type != "flash_card"
            and _overlay_active_during_speaker(overlay.start, overlay.end, manifest)
            and _chin_rect_violation(rect, float(analysis.face.chin_y_p95))
        ):
            violations.append(
                QaViolation(
                    code="QA_CHIN",
                    severity="error",
                    message=f"overlay {overlay.type} violates chin safe guideline",
                    details={"rect": rect.model_dump(), "overlay_type": overlay.type},
                )
            )

    for seg_idx, (seg, _out_start, _out_end) in enumerate(_output_timeline(manifest.segments)):
        pip = _pip_rect_for_segment(seg)
        if pip is None:
            continue
        for code, msg in _rect_violates_ig_zones(pip):
            code_use = "QA_PIP_RAIL" if code == "QA_IG_RAIL" else code
            violations.append(
                QaViolation(
                    code=code_use,
                    severity="error",
                    message=f"{msg} (PiP segment {seg_idx})",
                    details={"rect": pip.model_dump(), "pip_segment_index": seg_idx},
                )
            )

    mask_root = overlay_mask_dir
    if mask_root is not None and mask_root.is_dir():
        for label in QA_STRIP_LABELS:
            mask_file = mask_root / f"{label}.png"
            if not mask_file.is_file():
                violations.append(
                    QaViolation(
                        code="QA_MASK_MISSING",
                        severity="warning",
                        message=f"missing overlay alpha mask for frame {label}",
                        details={"path": str(mask_file)},
                    )
                )
                continue
            chin_for_label = None
            label_t = timestamps[label]
            if (
                label != "cover"
                and chin_mask_full is not None
                and _speaker_at_time(label_t, manifest)
                and not _flash_card_at_time(label_t, manifest)
                and not _fullscreen_list_at_time(label_t, manifest)
            ):
                chin_for_label = chin_mask_full
            violations.extend(
                _alpha_mask_violations(mask_file, chin_for_label, label=label)
            )
    elif mask_root is not None:
        for label in QA_STRIP_LABELS:
            violations.append(
                QaViolation(
                    code="QA_MASK_MISSING",
                    severity="warning",
                    message=f"missing overlay alpha mask for frame {label}",
                    details={"path": str(mask_root / f"{label}.png")},
                )
            )

    return violations


def _default_overlay_mask_dir(video_path: Path) -> Path:
    return video_path.parent / f"{video_path.stem}_overlay_mask"


def qa_timestamps_for_video(
    video_path: Path,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    cover_path: Path | None = None,
) -> dict[str, float]:
    timestamps = qa_frame_timestamps(manifest, analysis, cover_path=cover_path)
    video_duration = _probe_video_duration(video_path)
    return _clamp_timestamps_for_video(
        timestamps,
        reel_duration=_reel_duration(manifest),
        video_duration=video_duration,
    )


def generate_qa_artifacts(
    video_path: Path,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    cover_path: Path | None,
    out_dir: Path,
    *,
    overlay_mask_dir: Path | None = None,
) -> QaReport:
    out_dir.mkdir(parents=True, exist_ok=True)
    mask_dir = overlay_mask_dir if overlay_mask_dir is not None else _default_overlay_mask_dir(video_path)
    timestamps = qa_timestamps_for_video(
        video_path,
        manifest,
        analysis,
        cover_path=cover_path,
    )

    with tempfile.TemporaryDirectory(prefix="qa_frames_") as tmp:
        cells = _sample_frames(
            video_path,
            timestamps,
            cover_path=cover_path,
            tmp_dir=Path(tmp),
        )
        strip_path = out_dir / "qa_strip.jpg"
        ig_mask_path = out_dir / "qa_ig_mask.jpg"
        strip = _build_contact_sheet(cells)
        strip.save(strip_path, quality=90)
        ig_sheet = _build_ig_mask_sheet(
            cells,
            chin_y_p95=analysis.face.chin_y_p95,
            framing_mode=manifest.framing_mode,
        )
        ig_sheet.save(ig_mask_path, quality=85)

    violations = _check_collisions(manifest, analysis, timestamps, mask_dir)

    passed = report_passed(violations)
    report = QaReport(
        passed=passed,
        violations=violations,
        qa_strip_path=strip_path,
        qa_ig_mask_path=ig_mask_path,
        frames=timestamps,
    )
    report_json = out_dir / "qa_report.json"
    payload = report.model_dump(mode="json")
    report_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return report


def rect_intersects_preview_dead_zone(rect: OverlayRect) -> bool:
    """Return True if preview-scaled rect overlaps the IG dead-zone mask."""
    mask = _build_ig_dead_zone_mask(PREVIEW_WIDTH, PREVIEW_HEIGHT)
    x1, y1, x2, y2 = _scale_rect_to_preview(rect)
    x1 = max(0, min(x1, PREVIEW_WIDTH - 1))
    x2 = max(0, min(x2, PREVIEW_WIDTH))
    y1 = max(0, min(y1, PREVIEW_HEIGHT - 1))
    y2 = max(0, min(y2, PREVIEW_HEIGHT))
    if x2 <= x1 or y2 <= y1:
        return False
    region = mask[y1:y2, x1:x2]
    return bool(region.any())