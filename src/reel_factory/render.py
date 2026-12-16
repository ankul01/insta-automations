"""Preview rendering and overlay alpha-mask export for QA (RF-04 subset for RF-05)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from reel_factory.qa import (
    PREVIEW_HEIGHT,
    PREVIEW_WIDTH,
    QA_STRIP_LABELS,
    QaRuntimeError,
    generate_qa_artifacts,
    qa_frame_timestamps,
)
from reel_factory.schema import AnalysisResult, OverlayRect, ReelManifest, TimelineSegment
from reel_factory.validator import _output_timeline

logger = logging.getLogger(__name__)

RENDER_TIMEOUT_SEC = 120


def get_pip_rect(segment: TimelineSegment) -> OverlayRect | None:
    if segment.pip_position == "bottom_left":
        return OverlayRect(x1=60, y1=1080, x2=340, y2=1360)
    if segment.pip_position == "top_left":
        return OverlayRect(x1=60, y1=260, x2=340, y2=540)
    return None


def _scale_rect(rect: OverlayRect) -> tuple[int, int, int, int]:
    sx = PREVIEW_WIDTH / 1080
    sy = PREVIEW_HEIGHT / 1920
    return (
        round(rect.x1 * sx),
        round(rect.y1 * sy),
        round(rect.x2 * sx),
        round(rect.y2 * sy),
    )


def _active_overlay_rects_at(t: float, manifest: ReelManifest) -> list[OverlayRect]:
    rects: list[OverlayRect] = []
    for seg, out_start, out_end in _output_timeline(manifest.segments):
        if out_start <= t < out_end:
            pip = get_pip_rect(seg)
            if pip is not None:
                rects.append(pip)
    for overlay in manifest.overlays:
        if overlay.start <= t < overlay.end and overlay.rect is not None:
            rects.append(overlay.rect)
    return rects


def export_overlay_masks(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    mask_dir: Path,
    *,
    cover_path: Path | None = None,
) -> dict[str, Path]:
    mask_dir.mkdir(parents=True, exist_ok=True)
    timestamps = qa_frame_timestamps(manifest, analysis, cover_path=cover_path)
    written: dict[str, Path] = {}
    for label in QA_STRIP_LABELS:
        t = timestamps[label]
        img = Image.new("L", (PREVIEW_WIDTH, PREVIEW_HEIGHT), 0)
        draw = ImageDraw.Draw(img)
        for rect in _active_overlay_rects_at(t, manifest):
            x1, y1, x2, y2 = _scale_rect(rect)
            draw.rectangle([(x1, y1), (x2, y2)], fill=255)
        path = mask_dir / f"{label}.png"
        img.save(path)
        written[label] = path
    return written


def render_preview_mp4(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vf",
        f"scale={PREVIEW_WIDTH}:{PREVIEW_HEIGHT}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(dest),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=RENDER_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise QaRuntimeError("preview render failed") from exc
    if proc.returncode != 0:
        raise QaRuntimeError("preview render failed")


def run_preview_pipeline(
    *,
    source_video: Path,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    output_video: Path,
    cover_path: Path | None = None,
    skip_qa: bool = False,
) -> tuple[Path | None, bool]:
    """Render preview MP4, export QA masks, optionally run QA. Returns (ig_mask_path, qa_passed)."""
    render_preview_mp4(source_video, output_video)
    mask_dir = output_video.parent / f"{output_video.stem}_overlay_mask"
    export_overlay_masks(manifest, analysis, mask_dir, cover_path=cover_path)
    if skip_qa:
        return None, True
    report = generate_qa_artifacts(
        output_video,
        manifest,
        analysis,
        cover_path,
        output_video.parent,
        overlay_mask_dir=mask_dir,
    )
    logger.info("QA IG mask: %s", report.qa_ig_mask_path)
    return report.qa_ig_mask_path, report.passed