"""SRT/cards export and Pillow kinetic caption compositing."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from reel_factory.cards import load_font
from reel_factory.media_prep import INTERMEDIATE_X264_VENC
from reel_factory.schema import AnalysisResult, NarrativeCaption, ReelManifest, WordTiming


def _narrative_to_word_timings(cap: NarrativeCaption) -> list[WordTiming]:
    tokens = cap.text.split()
    if not tokens:
        return []
    span = max(cap.end - cap.start, 0.001)
    step = span / len(tokens)
    return [
        WordTiming(
            word=tok,
            start=cap.start + i * step,
            end=cap.start + (i + 1) * step,
        )
        for i, tok in enumerate(tokens)
    ]
from reel_factory.validator import output_timeline

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PHRASE_MIN_WORDS = 3
_PHRASE_MAX_WORDS = 4
_RENDER_TIMEOUT_SEC = 300

_CAP_X_MIN = 60
_CAP_X_MAX = 900


@dataclass(frozen=True)
class CaptionPlacement:
    image: Image.Image
    x: int
    y: int


def default_captions_css_path() -> Path:
    packaged = Path(__file__).resolve().parent.parent / "templates" / "captions.css"
    if packaged.is_file():
        return packaged
    return _REPO_ROOT / "templates" / "captions.css"


def _format_srt_time(sec: float) -> str:
    ms = round(sec * 1000)
    h = ms // 3_600_000
    ms %= 3_600_000
    m = ms // 60_000
    ms %= 60_000
    s = ms // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _narrative_as_word_timings(captions_list: list[NarrativeCaption]) -> list[WordTiming]:
    return [
        WordTiming(word=cap.text, start=cap.start, end=cap.end) for cap in captions_list
    ]


def export_srt(
    words: list[WordTiming],
    out_path: Path,
    max_words_per_line: int = 4,
    *,
    manifest: ReelManifest | None = None,
) -> Path:
    if manifest is not None and manifest.narrative_captions:
        words = sorted(
            words + _narrative_as_word_timings(manifest.narrative_captions),
            key=lambda w: w.start,
        )
    lines: list[str] = []
    cue_idx = 1
    chunk: list[WordTiming] = []
    for word in words:
        chunk.append(word)
        if len(chunk) >= max_words_per_line:
            lines.append(str(cue_idx))
            lines.append(f"{_format_srt_time(chunk[0].start)} --> {_format_srt_time(chunk[-1].end)}")
            lines.append(" ".join(w.word for w in chunk))
            lines.append("")
            cue_idx += 1
            chunk = []
    if chunk:
        lines.append(str(cue_idx))
        lines.append(f"{_format_srt_time(chunk[0].start)} --> {_format_srt_time(chunk[-1].end)}")
        lines.append(" ".join(w.word for w in chunk))
        lines.append("")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def export_cards_txt(manifest: ReelManifest, out_path: Path) -> Path:
    lines = [
        f"reel_id={manifest.reel_id}",
        f"top_header={manifest.top_header_text}",
        f"hook_badge={manifest.hook_badge_text}",
    ]
    for overlay in manifest.overlays:
        if overlay.type == "flash_card":
            lines.append(
                f"overlay:flash_card:{overlay.start:.3f}-{overlay.end:.3f}:{overlay.text}"
            )
        elif overlay.type == "info_card":
            lines.append(
                f"overlay:info_card:{overlay.start:.3f}-{overlay.end:.3f}:{overlay.title}"
            )
            for bullet in overlay.bullets:
                lines.append(f"  bullet:{bullet.text}:{bullet.start:.3f}-{bullet.end:.3f}")
        elif overlay.type == "cta":
            lines.append(
                f"overlay:cta:{overlay.start:.3f}-{overlay.end:.3f}:"
                f"{overlay.handle}:{overlay.tagline}"
            )
    if manifest.cta is not None:
        lines.append(f"cta:{manifest.cta.handle}:{manifest.cta.tagline}")
    for hi in manifest.caption_highlights:
        lines.append(f"highlight:{hi.text}:{hi.start:.3f}-{hi.end:.3f}")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def map_words_to_output_timeline(
    analysis: AnalysisResult,
    manifest: ReelManifest,
) -> list[WordTiming]:
    timeline = output_timeline(manifest.segments)
    mapped: list[WordTiming] = []

    primary_path = analysis.primary_clip.source_path
    primary_name = Path(primary_path).name

    for seg_idx, (seg, out_start, out_end) in enumerate(timeline):
        if seg.type == "speaker":
            if seg.source_path:
                src_name = Path(seg.source_path).name
                if seg.source_path != primary_path and src_name != primary_name:
                    continue
            audio_start = out_start
            if seg_idx > 0:
                audio_start = out_start - seg.j_cut_lead_sec
            for word in analysis.words:
                if word.end <= seg.start or word.start >= seg.end:
                    continue
                out_word_start = audio_start + (word.start - seg.start)
                out_word_end = audio_start + (word.end - seg.start)
                mapped.append(
                    WordTiming(
                        word=word.word,
                        start=out_word_start,
                        end=out_word_end,
                    )
                )
            continue

        if seg.type not in {"broll", "montage_broll"}:
            continue

        sync = seg.speaker_sync_start
        if sync is None:
            sync = min(max(0.0, out_start), analysis.primary_clip.duration)
        pip_dur = seg.end - seg.start
        for word in analysis.words:
            if word.end <= sync or word.start >= sync + pip_dur:
                continue
            mapped.append(
                WordTiming(
                    word=word.word,
                    start=out_start + (word.start - sync),
                    end=out_start + (word.end - sync),
                )
            )

    mapped.sort(key=lambda w: w.start)
    # Dedupe overlapping entries from multi-segment mapping.
    deduped: list[WordTiming] = []
    for word in mapped:
        if deduped and deduped[-1].word == word.word and abs(deduped[-1].start - word.start) < 0.02:
            continue
        deduped.append(word)
    return deduped


def batch_phrase_chunks(words: list[WordTiming]) -> list[list[WordTiming]]:
    if not words:
        return []
    chunks: list[list[WordTiming]] = []
    i = 0
    while i < len(words):
        remaining = len(words) - i
        if remaining <= _PHRASE_MAX_WORDS:
            tail = words[i:]
            if tail and chunks and len(tail) < _PHRASE_MIN_WORDS:
                prev = chunks[-1]
                if len(prev) + len(tail) <= _PHRASE_MAX_WORDS:
                    prev.extend(tail)
                else:
                    chunks.append(tail)
            else:
                chunks.append(tail)
            break
        take = _PHRASE_MAX_WORDS
        if remaining - take in {1, 2}:
            take = _PHRASE_MIN_WORDS
        chunks.append(words[i : i + take])
        i += take
    return chunks


def flash_suppression_windows(manifest: ReelManifest) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    for overlay in manifest.overlays:
        if overlay.type == "flash_card" or (
            overlay.type == "info_card" and overlay.style == "fullscreen_list"
        ):
            windows.append((overlay.start, overlay.end))
    return windows


def phrase_enabled_on_timeline(
    start: float,
    end: float,
    *,
    flash_windows: list[tuple[float, float]],
) -> bool:
    for fw_start, fw_end in flash_windows:
        if start < fw_end and end > fw_start:
            return False
    return True


def caption_band_y(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    canvas_h: int,
    scale: float,
) -> tuple[int, int]:
    if manifest.framing_mode in {"framed_4x3_top_header", "standard_safe"}:
        y1 = int(1090 * scale)
        y2 = int(1480 * scale)
    else:
        y1 = int(max(250, analysis.safe_y_min) * scale)
        y2 = int(1480 * scale)
        if analysis.face.chin_y_p95 is not None:
            chin = int((analysis.face.chin_y_p95 + 40) * scale)
            y1 = max(y1, chin)
    y2 = min(y2, canvas_h - 40)
    return y1, y2


def pip_bottom_left_active_segments(manifest: ReelManifest) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    for seg, out_start, out_end in output_timeline(manifest.segments):
        if seg.pip_position == "bottom_left":
            spans.append((out_start, out_end))
    return spans


def _wrap_phrase_lines(
    words: list[WordTiming],
    *,
    font: ImageFont.FreeTypeFont,
    em_font: ImageFont.FreeTypeFont,
    highlights: set[str],
    max_width: int,
) -> list[list[tuple[WordTiming, ImageFont.FreeTypeFont]]]:
    lines: list[list[tuple[WordTiming, ImageFont.FreeTypeFont]]] = []
    current: list[tuple[WordTiming, ImageFont.FreeTypeFont]] = []
    current_w = 0
    pad = 16
    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    inner = max(32, max_width - pad * 2)

    def _font_for(word: WordTiming) -> ImageFont.FreeTypeFont:
        use_em = word.word.strip(".,!?").lower() in highlights
        return em_font if use_em else font

    for word in words:
        f = _font_for(word)
        piece = word.word + " "
        pw = int(draw.textbbox((0, 0), piece, font=f)[2])
        if current and current_w + pw > inner:
            lines.append(current)
            current = []
            current_w = 0
        current.append((word, f))
        current_w += pw
    if current:
        lines.append(current)
    return lines or [[]]


_GOLD_HIGHLIGHT = (255, 213, 79, 255)


def _draw_stroked_shadowed_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    *,
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    stroke_width: int = 3,
) -> None:
    draw.text(
        xy,
        text,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=(0, 0, 0, 220),
    )


def _render_phrase_png(
    words: list[WordTiming],
    highlights: set[str],
    width: int,
    *,
    scale: float = 1.0,
) -> Image.Image:
    font_size = max(18, int(52 * scale))
    font = load_font("sans_bold", font_size)
    em_font = load_font("serif_italic", font_size)
    pad = max(8, int(16 * scale))
    line_rows = _wrap_phrase_lines(
        words, font=font, em_font=em_font, highlights=highlights, max_width=width
    )
    line_h = font_size + max(4, int(6 * scale))
    height = max(line_h + pad * 2, pad * 2 + line_h * len(line_rows))
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow_layer)
    draw = ImageDraw.Draw(img)
    y = pad
    for row in line_rows:
        row_w = sum(int(f.getlength(word.word + " ")) for word, f in row)
        x = max(pad, (width - row_w) // 2)
        for word, f in row:
            token = word.word + " "
            is_hi = word.word.strip(".,!?").lower() in highlights
            fill = _GOLD_HIGHLIGHT if is_hi else (248, 244, 236, 255)
            shadow_draw.text((x + 2, y + 3), token, font=f, fill=(0, 0, 0, 140))
            _draw_stroked_shadowed_text(draw, (x, y), token, font=f, fill=fill)
            x += int(f.getlength(token))
        y += line_h
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=2))
    img = Image.alpha_composite(shadow_layer, img)
    bbox = img.getbbox() or (0, 0, width, line_h)
    return img.crop((0, 0, width, min(height, bbox[3] + pad)))


def _caption_layout_for_chunk(
    chunk: list[WordTiming],
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    canvas_w: int,
    canvas_h: int,
) -> CaptionPlacement:
    scale = canvas_w / 1080.0
    y1, y2 = caption_band_y(manifest, analysis, canvas_h=canvas_h, scale=scale)
    cap_x_min = int(_CAP_X_MIN * scale)
    cap_x_max = int(_CAP_X_MAX * scale)
    overlay_w = int((_CAP_X_MAX - _CAP_X_MIN) * scale)
    pip_spans = pip_bottom_left_active_segments(manifest)
    pip_rect_w = int(280 * scale)
    highlights = {h.text.lower() for h in manifest.caption_highlights}
    x = cap_x_min
    for p0, p1 in pip_spans:
        if chunk[0].start < p1 and chunk[-1].end > p0:
            x = max(x, pip_rect_w + int(72 * scale))
    chunk_w = min(overlay_w, max(32, cap_x_max - x))
    img = _render_phrase_png(chunk, highlights, chunk_w, scale=scale)
    y = min(y1, max(int(250 * scale), y2 - img.height))
    return CaptionPlacement(image=img, x=x, y=y)


def narrative_caption_placements_at(
    t: float,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    canvas_w: int,
    canvas_h: int,
) -> list[CaptionPlacement]:
    if not manifest.narrative_captions:
        return []
    flash_windows = flash_suppression_windows(manifest)
    placements: list[CaptionPlacement] = []
    for cap in manifest.narrative_captions:
        if not (cap.start <= t < cap.end):
            continue
        if not phrase_enabled_on_timeline(cap.start, cap.end, flash_windows=flash_windows):
            continue
        chunk = _narrative_to_word_timings(cap)
        if not chunk:
            continue
        placements.append(
            _caption_layout_for_chunk(
                chunk,
                manifest,
                analysis,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
            )
        )
    return placements


def active_caption_placements_at(
    t: float,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    canvas_w: int,
    canvas_h: int,
) -> list[CaptionPlacement]:
    """Return kinetic caption overlays active at output timeline time ``t``."""
    words = map_words_to_output_timeline(analysis, manifest)
    flash_windows = flash_suppression_windows(manifest)
    placements: list[CaptionPlacement] = []
    for chunk in batch_phrase_chunks(words):
        if not chunk:
            continue
        if not (chunk[0].start <= t < chunk[-1].end):
            continue
        if not phrase_enabled_on_timeline(chunk[0].start, chunk[-1].end, flash_windows=flash_windows):
            continue
        placements.append(
            _caption_layout_for_chunk(
                chunk,
                manifest,
                analysis,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
            )
        )
    placements.extend(
        narrative_caption_placements_at(
            t,
            manifest,
            analysis,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
        )
    )
    return placements


def _ensure_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg must be on PATH")


def _maybe_pycaps_render(
    video_path: Path,
    analysis: AnalysisResult,
    manifest: ReelManifest,
    out_path: Path,
    template_css_path: Path,
) -> Path | None:
    renderer_env = os.environ.get("REEL_CAPTION_RENDERER", "").lower()
    if renderer_env not in {"pycaps", "css"}:
        return None
    try:
        from pycaps import CapsPipelineBuilder, PictexSubtitleRenderer  # type: ignore[import-not-found]
    except ImportError:
        return None
    words = map_words_to_output_timeline(analysis, manifest)
    builder = CapsPipelineBuilder.from_words(words)
    renderer_cls = PictexSubtitleRenderer
    if renderer_env == "css":
        from pycaps import CssSubtitleRenderer  # type: ignore[import-not-found]

        renderer_cls = CssSubtitleRenderer
    renderer = renderer_cls(css_path=str(template_css_path))
    builder.render(video_path=str(video_path), renderer=renderer, output_path=str(out_path))
    return Path(out_path)


def render_kinetic_captions(
    video_path: Path,
    analysis: AnalysisResult,
    manifest: ReelManifest,
    out_path: Path,
    *,
    template_css_path: Path | None = None,
) -> Path:
    css_path = template_css_path or default_captions_css_path()
    pycaps_out = _maybe_pycaps_render(video_path, analysis, manifest, out_path, css_path)
    if pycaps_out is not None:
        return pycaps_out

    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe must be on PATH")
    _ensure_ffmpeg()
    words = map_words_to_output_timeline(analysis, manifest)
    flash_windows = flash_suppression_windows(manifest)
    chunks = batch_phrase_chunks(words)

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if probe.returncode != 0:
        raise RuntimeError("ffprobe could not read video dimensions")
    wh_raw = (probe.stdout or "").strip()
    if not wh_raw or "," not in wh_raw:
        raise RuntimeError("ffprobe returned invalid width,height")
    wh = wh_raw.split(",")
    canvas_w, canvas_h = int(wh[0]), int(wh[1])

    scratch = out_path.parent / "_caption_tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    inputs: list[Path] = [video_path]
    filters: list[str] = []
    last_v = "[0:v]"
    for idx, chunk in enumerate(chunks):
        if not chunk:
            continue
        if not phrase_enabled_on_timeline(chunk[0].start, chunk[-1].end, flash_windows=flash_windows):
            continue
        placement = _caption_layout_for_chunk(
            chunk,
            manifest,
            analysis,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
        )
        png_path = scratch / f"cap_{idx}.png"
        placement.image.save(png_path)
        inputs.append(png_path)
        in_idx = len(inputs) - 1
        enable = f"between(t,{chunk[0].start:.3f},{chunk[-1].end:.3f})"
        out_label = f"[vcap{idx}]"
        filters.append(
            f"{last_v}[{in_idx}:v]overlay=x={placement.x}:y={placement.y}:enable='{enable}'{out_label}"
        )
        last_v = out_label

    nar_idx = 0
    for cap in manifest.narrative_captions:
        if not phrase_enabled_on_timeline(
            cap.start, cap.end, flash_windows=flash_windows
        ):
            continue
        chunk = _narrative_to_word_timings(cap)
        if not chunk:
            continue
        placement = _caption_layout_for_chunk(
            chunk,
            manifest,
            analysis,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
        )
        png_path = scratch / f"nar_{nar_idx}.png"
        placement.image.save(png_path)
        inputs.append(png_path)
        in_idx = len(inputs) - 1
        enable = f"between(t,{cap.start:.3f},{cap.end:.3f})"
        out_label = f"[vcapn{nar_idx}]"
        filters.append(
            f"{last_v}[{in_idx}:v]overlay=x={placement.x}:y={placement.y}:enable='{enable}'{out_label}"
        )
        last_v = out_label
        nar_idx += 1

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not filters:
        shutil.copy2(video_path, out)
        return out

    argv: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    for inp in inputs:
        argv.extend(["-i", str(inp)])
    argv.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            last_v,
            "-map",
            "0:a?",
            *INTERMEDIATE_X264_VENC,
            "-movflags",
            "+write_colr",
            "-c:a",
            "copy",
            str(out),
        ]
    )
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=_RENDER_TIMEOUT_SEC,
        check=False,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-400:]
        raise RuntimeError(f"kinetic captions failed: {tail}")
    return out


def build_caption_overlay_filter_expressions(manifest: ReelManifest, analysis: AnalysisResult) -> str:
    """Test helper: serialized enable expressions for kinetic overlays."""
    words = map_words_to_output_timeline(analysis, manifest)
    flash_windows = flash_suppression_windows(manifest)
    parts: list[str] = []
    for chunk in batch_phrase_chunks(words):
        if not chunk:
            continue
        enabled = phrase_enabled_on_timeline(chunk[0].start, chunk[-1].end, flash_windows=flash_windows)
        if enabled:
            parts.append(f"between(t,{chunk[0].start:.3f},{chunk[-1].end:.3f})")
    return ";".join(parts)