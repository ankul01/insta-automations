"""Pure-Python motion renderer: FFmpeg graphs with Pillow overlays only."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from reel_factory import captions, cards, timeline_audio
from reel_factory.media_prep import (
    concat_av_segments,
    normalize_to_proxy,
    prep_speaker_av,
)
from reel_factory.schema import AnalysisResult, BrollIndex, ReelManifest, TimelineSegment
from reel_factory.validator import (
    output_timeline,
    reel_duration,
    resolve_cta_start,
    validate_manifest,
)

_RENDER_TIMEOUT_SEC = 600
_PREVIEW_SIZE = (540, 960)
_FINAL_SIZE = (1080, 1920)


class RenderError(Exception):
    """Raised when render preflight or FFmpeg processing fails."""


@dataclass
class RenderOutputs:
    reel_id: str
    preview_mp4: Path | None
    final_mp4: Path | None
    srt: Path | None
    cards_txt: Path | None
    cover_jpg: Path | None
    work_dir: Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_media_path(path_str: str, *, media_root: Path) -> Path:
    path = Path(path_str)
    if path.is_file():
        return path
    candidate = media_root / path
    if candidate.is_file():
        return candidate
    raise RenderError(f"media not found: {path_str}")


def pip_overlay_position(
    pip_position: str,
    canvas_w: int,
    canvas_h: int,
    *,
    pip_w: int,
    pip_h: int,
) -> tuple[int, int]:
    margin = 48
    if pip_position == "bottom_left":
        return margin, canvas_h - pip_h - margin - 120
    if pip_position == "top_left":
        return margin, margin + 160
    if pip_position == "bottom_right":
        raise RenderError("pip_position bottom_right is forbidden")
    return 0, 0


def build_segment_video_filter(
    seg: TimelineSegment,
    *,
    canvas_w: int,
    canvas_h: int,
    framing_mode: str,
    micro_zoom: bool,
    duration_sec: float,
) -> str:
    filters: list[str] = []
    if framing_mode in {"framed_4x3_top_header", "standard_safe"}:
        box_w = canvas_w
        box_h = int(canvas_w * 3 / 4)  # horizontal 4:3 (e.g. 1080x810 at full canvas)
        y_off = int(260 * canvas_h / 1920)
        base = (
            f"scale={box_w}:{box_h}:force_original_aspect_ratio=decrease,"
            f"pad={canvas_w}:{canvas_h}:{0}:{y_off}:color=0x141418"
        )
    else:
        base = f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,crop={canvas_w}:{canvas_h}"
    filters.append(base)
    if micro_zoom:
        z_w, z_h = canvas_w * 2, canvas_h * 2
        frames = max(1, int(duration_sec * 30))
        zoom = (
            f"scale={z_w}:{z_h},zoompan=z='min(zoom+0.0007,1.07)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"fps=30:s={canvas_w}x{canvas_h}:d={frames}"
        )
        filters.append(zoom)
    else:
        filters.append("fps=30,format=yuv420p,setsar=1")
    return ",".join(filters)


def build_rewind_filter(at_sec: float, duration_sec: float) -> str:
    return (
        f"reverse=1,trim=duration={duration_sec:.3f},setpts=PTS-STARTPTS,"
        f"overlay=enable='between(t,{at_sec:.3f},{at_sec + duration_sec:.3f})'"
    )


def build_filter_complex(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    mode: Literal["preview", "final"],
) -> str:
    """Return a representative filter_complex snippet for tests (overlay-only, no drawtext)."""
    canvas_w, canvas_h = _FINAL_SIZE if mode == "final" else _PREVIEW_SIZE
    parts: list[str] = []
    timeline = output_timeline(manifest.segments)
    for seg, out_start, out_end in timeline:
        dur = out_end - out_start
        vf = build_segment_video_filter(
            seg,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            framing_mode=manifest.framing_mode,
            micro_zoom=seg.micro_zoom,
            duration_sec=dur,
        )
        parts.append(f"[v]trim=duration={dur:.3f},{vf}[seg{out_start:.2f}]")
        if seg.pip_position in {"bottom_left", "top_left"}:
            px, py = pip_overlay_position(seg.pip_position, canvas_w, canvas_h, pip_w=280, pip_h=158)
            parts.append(f"[pip]scale=280:158[ps];[seg{out_start:.2f}][ps]overlay=x={px}:y={py}[segpip]")
    for rw in manifest.rewinds:
        parts.append(build_rewind_filter(rw.at_sec, rw.duration_sec))
    cta_start = resolve_cta_start(manifest)
    fade = manifest.cta.fade_in_sec if manifest.cta else 0.2
    parts.append(f"[vout]overlay=enable='between(t,{cta_start:.3f},{reel_duration(manifest):.3f})':alpha='if(lt(t-{cta_start},{fade}),(t-{cta_start})/{fade},1)'")
    cap_expr = captions.build_caption_overlay_filter_expressions(manifest, analysis)
    if cap_expr:
        parts.append(f"[vcap]overlay=enable='{cap_expr}'")
    return ";".join(parts)


def _assert_no_forbidden_ffmpeg(argv: list[str]) -> None:
    joined = " ".join(argv)
    if re.search(r"drawtext", joined, re.IGNORECASE):
        raise RenderError("drawtext is forbidden in render pipeline")
    if re.search(r"-f\s+concat", joined, re.IGNORECASE):
        raise RenderError("concat demuxer is forbidden; use filter_complex concat")


def _ffprobe_wh(path: Path) -> tuple[int, int]:
    proc = subprocess.run(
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
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    parts = (proc.stdout or "0,0").strip().split(",")
    return int(parts[0]), int(parts[1])


def _run_ffmpeg(argv: list[str], *, context: str) -> None:
    _assert_no_forbidden_ffmpeg(argv)
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=_RENDER_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RenderError(f"{context} failed") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-400:]
        raise RenderError(f"{context} failed: {tail}")


def _clear_scratch(scratch: Path) -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    for child in scratch.iterdir():
        if child.is_file():
            child.unlink()
        elif child.is_dir():
            shutil.rmtree(child)


def _speaker_sync_start(
    seg: TimelineSegment,
    analysis: AnalysisResult,
    out_start: float,
) -> float:
    if seg.speaker_sync_start is not None:
        return min(max(0.0, seg.speaker_sync_start), analysis.primary_clip.duration)
    return min(max(0.0, out_start), analysis.primary_clip.duration)


def _render_segment_mp4(
    seg: TimelineSegment,
    *,
    manifest: ReelManifest,
    analysis: AnalysisResult,
    broll_index: BrollIndex | None,
    media_root: Path,
    scratch: Path,
    canvas_w: int,
    canvas_h: int,
    seg_idx: int,
) -> Path:
    out_seg = scratch / f"segment_{seg_idx:03d}.mp4"
    duration = seg.end - seg.start

    if seg.type == "speaker":
        src = _resolve_media_path(seg.source_path or analysis.primary_clip.source_path, media_root=media_root)
        proxy = normalize_to_proxy(src)
        if seg.is_final_outro:
            trim = prep_speaker_av(proxy, scratch / f"trim_{seg_idx}.mp4", start=seg.start, end=seg.end)
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(trim),
                    "-vf",
                    build_segment_video_filter(
                        seg,
                        canvas_w=canvas_w,
                        canvas_h=canvas_h,
                        framing_mode=manifest.framing_mode,
                        micro_zoom=seg.micro_zoom,
                        duration_sec=duration,
                    ),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "copy",
                    str(out_seg),
                ],
                context="speaker segment",
            )
            return out_seg
        trim = prep_speaker_av(proxy, scratch / f"trim_{seg_idx}.mp4", start=seg.start, end=seg.end)
        src_for_vf = trim
    else:
        if broll_index is None or not seg.broll_clip_id:
            raise RenderError("b-roll segment missing index")
        meta = broll_index.clips[seg.broll_clip_id]
        src = _resolve_media_path(meta.source_path, media_root=media_root)
        proxy = normalize_to_proxy(src)
        trim = prep_speaker_av(proxy, scratch / f"trim_{seg_idx}.mp4", start=seg.start, end=seg.end)
        src_for_vf = trim
        if seg.pip_position in {"bottom_left", "top_left"}:
            primary = _resolve_media_path(analysis.primary_clip.source_path, media_root=media_root)
            primary_proxy = normalize_to_proxy(primary)
            _, out_start, _ = output_timeline(manifest.segments)[seg_idx]
            sync = _speaker_sync_start(seg, analysis, out_start)
            pip_trim = prep_speaker_av(
                primary_proxy,
                scratch / f"pip_{seg_idx}.mp4",
                start=sync,
                end=min(sync + duration, analysis.primary_clip.duration),
            )
            px, py = pip_overlay_position(
                seg.pip_position, canvas_w, canvas_h, pip_w=int(280 * canvas_w / 1080), pip_h=int(158 * canvas_h / 1920)
            )
            vf_main = build_segment_video_filter(
                seg,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                framing_mode=manifest.framing_mode,
                micro_zoom=False,
                duration_sec=duration,
            )
            filter_complex = (
                f"[0:v]{vf_main}[base];[1:v]scale={int(280 * canvas_w / 1080)}:"
                f"{int(158 * canvas_h / 1920)}[pip];[base][pip]overlay=x={px}:y={py}[vout]"
            )
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(trim),
                    "-i",
                    str(pip_trim),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-map",
                    "0:a",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "copy",
                    str(out_seg),
                ],
                context="broll pip segment",
            )
            return out_seg

    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(src_for_vf),
            "-vf",
            build_segment_video_filter(
                seg,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                framing_mode=manifest.framing_mode,
                micro_zoom=seg.micro_zoom,
                duration_sec=duration,
            ),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(out_seg),
        ],
        context="segment render",
    )
    return out_seg


def _apply_rewinds_inplace(video_path: Path, manifest: ReelManifest, scratch: Path) -> Path:
    if not manifest.rewinds:
        return video_path
    out = scratch / "rewound.mp4"
    parts: list[str] = ["[0:v]split=2[main][rv]"]
    last = "[main]"
    for i, rw in enumerate(manifest.rewinds):
        parts.append(
            f"[rv]trim=start={rw.at_sec}:end={rw.at_sec + rw.duration_sec},reverse[r{i}]"
        )
        parts.append(
            f"{last}[r{i}]overlay=enable='between(t,{rw.at_sec:.3f},{rw.at_sec + rw.duration_sec:.3f})'[v{i}]"
        )
        last = f"[v{i}]"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(video_path),
            "-filter_complex",
            ";".join(parts),
            "-map",
            last,
            "-map",
            "0:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(out),
        ],
        context="rewind overlay",
    )
    return out


def _apply_card_overlays(
    video_path: Path,
    manifest: ReelManifest,
    scratch: Path,
    *,
    canvas_w: int,
    canvas_h: int,
) -> Path:
    overlays: list[tuple[Path, float, float, int, int]] = []
    hook = cards.render_hook_badge_png(manifest.hook_badge_text)
    hook_path = scratch / "hook.png"
    hook.save(hook_path)
    overlays.append((hook_path, 0.0, reel_duration(manifest), 40, 40))

    for i, overlay in enumerate(manifest.overlays):
        if overlay.type == "flash_card":
            rect = overlay.rect
            w = (rect.x2 - rect.x1) if rect else canvas_w
            h = (rect.y2 - rect.y1) if rect else canvas_h
            img = cards.render_flash_card_png(overlay.text, (w, h))
        elif overlay.type == "cta":
            img = cards.render_cta_png(overlay.handle, overlay.tagline)
            w, h = img.size
        else:
            layers = cards.render_info_card_layers(overlay.title, [b.text for b in overlay.bullets], (640, 380))
            img = layers.background
            w, h = img.size
        png = scratch / f"overlay_{i}.png"
        img.save(png)
        x = overlay.rect.x1 if overlay.rect else 60
        y = overlay.rect.y1 if overlay.rect else int(320 * canvas_h / 1920)
        overlays.append((png, overlay.start, overlay.end, x, y))

    if not overlays:
        return video_path

    out = scratch / "overlaid.mp4"
    inputs = [video_path, *[o[0] for o in overlays]]
    last = "[0:v]"
    filters: list[str] = []
    for idx, (_png, start, end, x, y) in enumerate(overlays, start=1):
        label = f"[ov{idx}]"
        enable = f"between(t,{start:.3f},{end:.3f})"
        filters.append(f"{last}[{idx}:v]overlay=x={x}:y={y}:enable='{enable}'{label}")
        last = label

    argv: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    for inp in inputs:
        argv.extend(["-i", str(inp)])
    argv.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            last,
            "-map",
            "0:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(out),
        ]
    )
    _run_ffmpeg(argv, context="card overlays")
    return out


def _mux_av(video_path: Path, audio_path: Path, out_path: Path) -> None:
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-r",
            "30",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ],
        context="final mux",
    )


def render_reel(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    broll_index: BrollIndex | None = None,
    work_dir: Path | None = None,
    export_dir: Path | None = None,
    mode: Literal["preview", "final"] = "preview",
    sfx_dir: Path | None = None,
    media_root: Path | None = None,
) -> RenderOutputs:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RenderError("ffmpeg and ffprobe must be on PATH")

    issues = validate_manifest(manifest, analysis, broll_index)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        codes = ", ".join(f"{i.code}: {i.message}" for i in errors)
        raise RenderError(f"manifest validation failed: {codes}")

    root = media_root or _repo_root()
    work = Path(work_dir or Path("work"))
    export = Path(export_dir or Path("Export"))
    sfx = Path(sfx_dir or root / "assets" / "sfx")
    reel_id = manifest.reel_id
    reel_work = work / reel_id
    scratch = reel_work / "_render_tmp"
    _clear_scratch(scratch)

    target_w, target_h = _FINAL_SIZE if mode == "final" else _PREVIEW_SIZE
    segment_paths: list[Path] = []
    for idx, seg in enumerate(manifest.segments):
        segment_paths.append(
            _render_segment_mp4(
                seg,
                manifest=manifest,
                analysis=analysis,
                broll_index=broll_index,
                media_root=root,
                scratch=scratch,
                canvas_w=target_w,
                canvas_h=target_h,
                seg_idx=idx,
            )
        )

    concat_out = scratch / "concat.mp4"
    concat_av_segments(segment_paths, concat_out)

    video = _apply_rewinds_inplace(concat_out, manifest, scratch)
    video = _apply_card_overlays(video, manifest, scratch, canvas_w=target_w, canvas_h=target_h)
    captioned = scratch / "captioned.mp4"
    captions.render_kinetic_captions(video, analysis, manifest, captioned)

    mastered = timeline_audio.assemble_voice_bus(
        manifest,
        analysis,
        segment_paths,
        scratch,
        sfx_cues=manifest.sfx_cues,
        sfx_dir=sfx,
    )

    if mode == "preview":
        preview_path = reel_work / f"{reel_id}_preview.mp4"
        _mux_av(captioned, mastered, preview_path)
        return RenderOutputs(
            reel_id=reel_id,
            preview_mp4=preview_path,
            final_mp4=None,
            srt=None,
            cards_txt=None,
            cover_jpg=None,
            work_dir=reel_work,
        )

    export.mkdir(parents=True, exist_ok=True)
    final_path = export / f"{reel_id}_final.mp4"
    _mux_av(captioned, mastered, final_path)
    words = captions.map_words_to_output_timeline(analysis, manifest)
    srt_path = captions.export_srt(words, export / f"{reel_id}.srt")
    cards_path = captions.export_cards_txt(manifest, export / f"{reel_id}_cards.txt")
    cover_path: Path | None = None
    if manifest.cover_frame is not None:
        frame_src = _resolve_media_path(manifest.cover_frame.source_path, media_root=root)
        still = scratch / "cover_frame.jpg"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-y",
                "-ss",
                str(manifest.cover_frame.timestamp_sec),
                "-i",
                str(frame_src),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(still),
            ],
            context="cover extract",
        )
        cover_path = cards.render_cover_jpg(still, manifest.cover_frame.title, export / f"{reel_id}_cover.jpg")

    return RenderOutputs(
        reel_id=reel_id,
        preview_mp4=None,
        final_mp4=final_path,
        srt=srt_path,
        cards_txt=cards_path,
        cover_jpg=cover_path,
        work_dir=reel_work,
    )