"""Pure-Python motion renderer: FFmpeg graphs with Pillow overlays only."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw

from reel_factory import captions, cards, timeline_audio
from reel_factory.media_prep import (
    INTERMEDIATE_X264_VENC,
    concat_av_segments,
    normalize_to_proxy,
    prep_speaker_av,
)
from reel_factory.qa import (
    QA_STRIP_LABELS,
    QaViolation,
    generate_qa_artifacts,
    qa_timestamps_for_video,
)
from reel_factory.schema import AnalysisResult, BrollIndex, ReelManifest, SfxCue, TimelineSegment
from reel_factory.validator import (
    output_timeline,
    reel_duration,
    resolve_cta_start,
    validate_manifest,
)

_RENDER_TIMEOUT_SEC = 600
_PREVIEW_SIZE = (720, 1280)
_FINAL_SIZE = (1080, 1920)
_UNSAFE_REEL_ID = re.compile(r"[/\\]|^\.\.?$|\.\.")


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
    qa_ig_mask_path: Path | None = None
    qa_passed: bool | None = None
    qa_violations: list[QaViolation] = field(default_factory=list)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _validate_reel_id(reel_id: str) -> None:
    if not reel_id or _UNSAFE_REEL_ID.search(reel_id):
        raise RenderError("reel_id must be a safe single path component")


def _reel_work_dir(work: Path, reel_id: str) -> Path:
    _validate_reel_id(reel_id)
    work = work.resolve()
    reel_work = (work / reel_id).resolve()
    if not reel_work.is_relative_to(work):
        raise RenderError("reel work path escapes work directory")
    return reel_work


def _safe_reel_artifact(parent: Path, reel_id: str, filename: str) -> Path:
    if filename != Path(filename).name:
        raise RenderError("unsafe artifact filename")
    parent = parent.resolve()
    target = (parent / reel_id / filename).resolve()
    if not target.is_relative_to(parent):
        raise RenderError("artifact path escapes work directory")
    return target


def _safe_export_path(export_dir: Path, reel_id: str, filename: str) -> Path:
    _validate_reel_id(reel_id)
    export_root = export_dir.resolve()
    target = (export_root / filename).resolve()
    if not target.is_relative_to(export_root):
        raise RenderError("export path escapes export directory")
    return target


def _scale_int(value: float, scale: float) -> int:
    scaled = value * scale
    return int(scaled) if scaled % 1 == 0 else int(scaled + 0.5)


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
    pip_w: int | None = None,
    pip_h: int | None = None,
) -> tuple[int, int, int, int]:
    _ = pip_w, pip_h
    if pip_position == "bottom_right":
        raise RenderError("pip_position bottom_right is forbidden")
    scale = canvas_w / 1080.0
    rect = cards.get_pip_rect(pip_position)
    w = max(1, int((rect.x2 - rect.x1) * scale))
    h = max(1, int((rect.y2 - rect.y1) * scale))
    x = max(int(60 * scale), int(rect.x1 * scale))
    y = max(int(250 * scale), int(rect.y1 * scale))
    y2_lim = int(1480 * scale)
    if y + h > y2_lim:
        y = max(int(250 * scale), y2_lim - h)
    return x, y, w, h


def _intermediate_video_argv(*, copy_audio: bool = False) -> list[str]:
    argv = list(INTERMEDIATE_X264_VENC)
    argv.extend(["-movflags", "+write_colr"])
    if copy_audio:
        argv.extend(["-c:a", "copy"])
    return argv


def _fill_crop_filter(target_w: int, target_h: int) -> str:
    return (
        f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{target_h}"
    )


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
    if framing_mode == "framed_4x3_top_header":
        box_w = canvas_w
        box_h = int(canvas_w * 3 / 4)
        y_off = int(350 * canvas_h / 1920)
        base = (
            f"{_fill_crop_filter(box_w, box_h)},"
            f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:{y_off}:color=0x141418"
        )
    else:
        base = _fill_crop_filter(canvas_w, canvas_h)
    filters.append(base)
    if micro_zoom:
        z_w, z_h = canvas_w * 2, canvas_h * 2
        frames = max(1, int(duration_sec * 30))
        zoom = (
            f"scale={z_w}:{z_h},zoompan=z='min(1.07,1+0.07*on/{frames})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"fps=30:s={canvas_w}x{canvas_h}:d=1"
        )
        filters.append(zoom)
    else:
        filters.append("fps=30,format=yuv420p,setsar=1")
    return ",".join(filters)


def build_split_screen_video_filter(
    *,
    canvas_w: int,
    canvas_h: int,
    split_ratio: float,
    framing_mode: str,
) -> str:
    divider = 4
    inner_h = canvas_h - divider
    top_h = max(2, (int(inner_h * split_ratio) // 2) * 2)
    bot_h = inner_h - top_h

    def _pane_vf(pane_w: int, pane_h: int) -> str:
        if framing_mode == "framed_4x3_top_header":
            box_w = pane_w
            box_h = int(pane_w * 3 / 4)
            if box_h > pane_h:
                box_h = pane_h
                box_w = int(box_h * 4 / 3)
            return (
                f"{_fill_crop_filter(box_w, box_h)},"
                f"pad={pane_w}:{pane_h}:(ow-iw)/2:(oh-ih)/2:color=0x141418"
            )
        return _fill_crop_filter(pane_w, pane_h)

    return (
        f"[0:v]{_pane_vf(canvas_w, top_h)},fps=30,format=yuv420p,setsar=1[top];"
        f"[1:v]{_pane_vf(canvas_w, bot_h)},fps=30,format=yuv420p,setsar=1[bot];"
        f"color=c=0x111114:s={canvas_w}x{divider}:r=30[rule];"
        f"[top][rule][bot]vstack=inputs=3:shortest=1[vout]"
    )


def build_rewind_filter(at_sec: float, duration_sec: float) -> str:
    return (
        f"reverse,trim=duration={duration_sec:.3f},setpts=PTS-STARTPTS,"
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
            px, py, pw, ph = pip_overlay_position(seg.pip_position, canvas_w, canvas_h)
            parts.append(f"[pip]scale={pw}:{ph}[ps];[seg{out_start:.2f}][ps]overlay=x={px}:y={py}[segpip]")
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


def _has_audio_stream(path: Path) -> bool:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return bool((proc.stdout or "").strip())


def _mux_video_with_audio(
    video_path: Path,
    audio_path: Path | None,
    out_path: Path,
    *,
    duration_sec: float,
) -> Path:
    if audio_path is not None and _has_audio_stream(audio_path):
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
                "copy",
                "-c:a",
                "aac",
                "-shortest",
                str(out_path),
            ],
            context="mux segment audio",
        )
        return out_path
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(video_path),
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-t",
            f"{duration_sec:.3f}",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-shortest",
            str(out_path),
        ],
        context="inject silent audio",
    )
    return out_path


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


def _clamp_speaker_sync(sync: float, duration: float, primary_duration: float) -> float:
    sync = min(max(0.0, sync), primary_duration)
    max_sync = max(0.0, primary_duration - duration)
    return min(sync, max_sync)


def _hook_window_end(manifest: ReelManifest) -> float:
    timeline = output_timeline(manifest.segments)
    if not timeline:
        return 3.0
    _seg, _start, end0 = timeline[0]
    return min(3.0, end0)


def _voice_sfx_cues(manifest: ReelManifest) -> list[SfxCue]:
    cues = list(manifest.sfx_cues)
    seen = {(c.at_sec, c.kind) for c in cues}
    for rw in manifest.rewinds:
        key = (rw.at_sec, rw.sfx)
        if key in seen:
            continue
        cues.append(SfxCue(at_sec=rw.at_sec, kind=rw.sfx, gain_db=-16.0))
        seen.add(key)
    return cues


def build_card_overlay_input_argv(path: Path, fade_in_sec: float, total_dur: float) -> list[str]:
    if fade_in_sec > 0:
        return ["-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(path)]
    return ["-i", str(path)]


def build_card_overlay_fade_filter(
    in_label: str, *, start: float, fade_in_sec: float, out_label: str
) -> str:
    return f"{in_label}format=rgba,fade=t=in:st={start:.3f}:d={fade_in_sec}:alpha=1{out_label}"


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

    if seg.type == "split_screen":
        assert seg.source_path and seg.secondary_source_path
        assert seg.secondary_start is not None and seg.secondary_end is not None
        primary_src = _resolve_media_path(seg.source_path, media_root=media_root)
        secondary_src = _resolve_media_path(seg.secondary_source_path, media_root=media_root)
        primary_proxy = normalize_to_proxy(primary_src)
        secondary_proxy = normalize_to_proxy(secondary_src)
        primary_trim = prep_speaker_av(
            primary_proxy,
            scratch / f"split_pri_{seg_idx}.mp4",
            start=seg.start,
            end=seg.end,
        )
        secondary_trim = prep_speaker_av(
            secondary_proxy,
            scratch / f"split_sec_{seg_idx}.mp4",
            start=seg.secondary_start,
            end=seg.secondary_end,
        )
        split_v = scratch / f"split_v_{seg_idx}.mp4"
        filter_complex = build_split_screen_video_filter(
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            split_ratio=seg.split_ratio,
            framing_mode=manifest.framing_mode,
        )
        _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-y",
                "-i",
                str(secondary_trim),
                "-i",
                str(primary_trim),
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-an",
                *_intermediate_video_argv(),
                str(split_v),
            ],
            context="split_screen segment",
        )
        audio_path: Path | None = None
        mode = seg.audio_mode
        if mode == "none":
            audio_path = None
        elif mode == "secondary" or (
            mode == "auto" and _has_audio_stream(secondary_trim)
        ):
            audio_path = secondary_trim
        elif mode == "mix" and _has_audio_stream(secondary_trim) and _has_audio_stream(
            primary_trim
        ):
            mixed = scratch / f"split_mix_{seg_idx}.wav"
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(primary_trim),
                    "-i",
                    str(secondary_trim),
                    "-filter_complex",
                    "[0:a][1:a]amix=inputs=2:duration=shortest:normalize=0[aout]",
                    "-map",
                    "[aout]",
                    str(mixed),
                ],
                context="split_screen mix audio",
            )
            audio_path = mixed
        else:
            audio_path = primary_trim if _has_audio_stream(primary_trim) else None
        return _mux_video_with_audio(split_v, audio_path, out_seg, duration_sec=duration)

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
                    *_intermediate_video_argv(copy_audio=True),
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
        broll_trim = prep_speaker_av(
            proxy, scratch / f"trim_{seg_idx}.mp4", start=seg.start, end=seg.end
        )
        primary = _resolve_media_path(analysis.primary_clip.source_path, media_root=media_root)
        primary_proxy = normalize_to_proxy(primary)
        _, out_start, _ = output_timeline(manifest.segments)[seg_idx]
        sync = _clamp_speaker_sync(
            _speaker_sync_start(seg, analysis, out_start),
            duration,
            analysis.primary_clip.duration,
        )
        voice_trim = prep_speaker_av(
            primary_proxy,
            scratch / f"voice_{seg_idx}.mp4",
            start=sync,
            end=sync + duration,
        )
        src_for_vf = broll_trim
        if seg.pip_position in {"bottom_left", "top_left"}:
            pip_trim = prep_speaker_av(
                primary_proxy,
                scratch / f"pip_{seg_idx}.mp4",
                start=sync,
                end=sync + duration,
            )
            px, py, pw, ph = pip_overlay_position(seg.pip_position, canvas_w, canvas_h)
            vf_main = build_segment_video_filter(
                seg,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                framing_mode=manifest.framing_mode,
                micro_zoom=False,
                duration_sec=duration,
            )
            filter_complex = (
                f"[0:v]{vf_main}[base];[1:v]scale={pw}:{ph}[pip];"
                f"[base][pip]overlay=x={px}:y={py}[vout]"
            )
            pip_vout = scratch / f"pip_vout_{seg_idx}.mp4"
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(broll_trim),
                    "-i",
                    str(pip_trim),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-an",
                    *_intermediate_video_argv(),
                    str(pip_vout),
                ],
                context="broll pip segment",
            )
            return _mux_video_with_audio(
                pip_vout,
                voice_trim,
                out_seg,
                duration_sec=duration,
            )

    vf = build_segment_video_filter(
        seg,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        framing_mode=manifest.framing_mode,
        micro_zoom=seg.micro_zoom,
        duration_sec=duration,
    )
    if seg.type in {"broll", "montage_broll"}:
        seg_v = scratch / f"broll_v_{seg_idx}.mp4"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-y",
                "-i",
                str(src_for_vf),
                "-vf",
                vf,
                "-an",
                *_intermediate_video_argv(),
                str(seg_v),
            ],
            context="broll segment video",
        )
        return _mux_video_with_audio(seg_v, voice_trim, out_seg, duration_sec=duration)

    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(src_for_vf),
            "-vf",
            vf,
            *_intermediate_video_argv(copy_audio=True),
            str(out_seg),
        ],
        context="segment render",
    )
    if not _has_audio_stream(out_seg):
        fixed = scratch / f"seg_audio_fix_{seg_idx}.mp4"
        return _mux_video_with_audio(out_seg, None, fixed, duration_sec=duration)
    return out_seg


def _apply_rewinds_inplace(video_path: Path, manifest: ReelManifest, scratch: Path) -> Path:
    if not manifest.rewinds:
        return video_path
    out = scratch / "rewound.mp4"
    n = len(manifest.rewinds)
    split_labels = "".join(f"[rv{i}]" for i in range(n))
    parts: list[str] = [f"[0:v]split={n + 1}[main]{split_labels}"]
    last = "[main]"
    for i, rw in enumerate(manifest.rewinds):
        s = rw.at_sec
        e = rw.at_sec + rw.duration_sec
        parts.append(
            f"[rv{i}]trim=start={s}:end={e},reverse,setpts=PTS-STARTPTS+{s:.3f}/TB[r{i}]"
        )
        parts.append(
            f"{last}[r{i}]overlay=enable='between(t,{s:.3f},{e:.3f})':eof_action=pass[v{i}]"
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
            *_intermediate_video_argv(copy_audio=True),
            str(out),
        ],
        context="rewind overlay",
    )
    return out


@dataclass
class _TimedOverlay:
    path: Path
    start: float
    end: float
    x: int
    y: int
    fade_in_sec: float = 0.0
    is_fullscreen_backdrop: bool = False


def _collect_timed_overlays(
    manifest: ReelManifest,
    scratch: Path,
    *,
    canvas_w: int,
    canvas_h: int,
) -> list[_TimedOverlay]:
    scale = canvas_w / 1080.0
    overlays: list[_TimedOverlay] = []

    hook_end = _hook_window_end(manifest)
    hook = cards.scale_hook_badge(cards.render_hook_badge_png(manifest.hook_badge_text), scale)
    hook_path = scratch / "hook.png"
    hook.save(hook_path)
    hook_y = (
        int(370 * scale)
        if manifest.framing_mode == "framed_4x3_top_header"
        else int(260 * scale)
    )
    hook_x = max(int(60 * scale), (canvas_w - hook.width) // 2)
    if hook_x + hook.width > int(900 * scale):
        hook_x = max(int(60 * scale), int(900 * scale) - hook.width)
    overlays.append(
        _TimedOverlay(
            hook_path,
            0.0,
            hook_end,
            hook_x,
            hook_y,
        )
    )

    if manifest.framing_mode == "framed_4x3_top_header":
        header_h = max(40, int(100 * scale))
        header = cards.render_top_header_png(
            manifest.top_header_text, canvas_w, band_height=header_h
        )
        header_path = scratch / "header.png"
        header.save(header_path)
        header_y = int(250 * scale)
        overlays.append(
            _TimedOverlay(
                header_path,
                0.0,
                reel_duration(manifest),
                0,
                header_y,
            )
        )

    for i, overlay in enumerate(manifest.overlays):
        if overlay.type == "flash_card":
            rect = overlay.rect
            if rect:
                w = _scale_int(rect.x2 - rect.x1, scale)
                h = _scale_int(rect.y2 - rect.y1, scale)
                x = _scale_int(rect.x1, scale)
                y = _scale_int(rect.y1, scale)
            else:
                w, h = canvas_w, canvas_h
                x, y = 0, 0
            img = cards.render_flash_card_png(overlay.text, (max(w, 1), max(h, 1)))
            png = scratch / f"overlay_{i}.png"
            img.save(png)
            overlays.append(
                _TimedOverlay(
                    png,
                    overlay.start,
                    overlay.end,
                    x,
                    y,
                    is_fullscreen_backdrop=rect is None,
                )
            )
        elif overlay.type == "cta":
            img = cards.render_cta_png(overlay.handle, overlay.tagline)
            if scale != 1.0:
                img = img.resize(
                    (_scale_int(img.size[0], scale), _scale_int(img.size[1], scale)),
                    resample=Image.Resampling.LANCZOS,
                )
            png = scratch / f"overlay_{i}.png"
            img.save(png)
            x = _scale_int(overlay.rect.x1, scale) if overlay.rect else _scale_int(60, scale)
            y = (
                _scale_int(overlay.rect.y1, scale)
                if overlay.rect
                else int(1260 * scale)
            )
            overlays.append(_TimedOverlay(png, overlay.start, overlay.end, x, y))
        elif overlay.type == "info_card":
            rect = overlay.rect
            if overlay.style == "fullscreen_list" and rect is None:
                bullet_max_w = int(800 * scale)
                layers = cards.render_info_card_layers(
                    overlay.title,
                    [b.text for b in overlay.bullets],
                    (canvas_w, canvas_h),
                    style="fullscreen_list",
                    cumulative=overlay.cumulative_bullets,
                    bullet_max_width=bullet_max_w,
                )
                scrim_path = scratch / f"overlay_{i}_scrim.png"
                layers.background.save(scrim_path)
                overlays.append(
                    _TimedOverlay(
                        scrim_path,
                        overlay.start,
                        overlay.end,
                        0,
                        0,
                        is_fullscreen_backdrop=True,
                    )
                )
                if layers.title_layer is not None:
                    title_path = scratch / f"overlay_{i}_title.png"
                    layers.title_layer.save(title_path)
                    overlays.append(
                        _TimedOverlay(
                            title_path,
                            overlay.start,
                            overlay.end,
                            0,
                            int(280 * scale),
                        )
                    )
                bullet_y = int(440 * scale)
                bullet_x = int(60 * scale)
                for bi, bullet in enumerate(overlay.bullets):
                    if bi >= len(layers.bullets):
                        break
                    bullet_path = scratch / f"overlay_{i}_bullet_{bi}.png"
                    layers.bullets[bi].save(bullet_path)
                    b_start = bullet.start
                    b_end = overlay.end if overlay.cumulative_bullets else bullet.end
                    overlays.append(
                        _TimedOverlay(
                            bullet_path,
                            b_start,
                            b_end,
                            bullet_x,
                            bullet_y,
                        )
                    )
                    bullet_y += layers.bullets[bi].height + max(12, int(16 * scale))
                continue
            if rect:
                card_w = _scale_int(rect.x2 - rect.x1, scale)
                card_h = _scale_int(rect.y2 - rect.y1, scale)
                x = _scale_int(rect.x1, scale)
                y = _scale_int(rect.y1, scale)
            else:
                card_w = _scale_int(640, scale)
                card_h = _scale_int(380, scale)
                x = _scale_int(100, scale)
                y = _scale_int(320, scale)
            card_w = max(1, card_w)
            card_h = max(1, card_h)
            layers = cards.render_info_card_layers(
                overlay.title,
                [b.text for b in overlay.bullets],
                (card_w, card_h),
                style=overlay.style,
                cumulative=overlay.cumulative_bullets,
            )
            inner_scale = card_w / 640.0
            bg_path = scratch / f"overlay_{i}_bg.png"
            layers.background.save(bg_path)
            overlays.append(_TimedOverlay(bg_path, overlay.start, overlay.end, x, y))
            row_step = max(24, int(72 * inner_scale))
            bullet_top = max(8, int(90 * inner_scale))
            for bi, bullet in enumerate(overlay.bullets):
                if bi >= len(layers.bullets):
                    break
                bullet_path = scratch / f"overlay_{i}_bullet_{bi}.png"
                layers.bullets[bi].save(bullet_path)
                b_start = bullet.start
                b_end = overlay.end if overlay.cumulative_bullets else bullet.end
                overlays.append(
                    _TimedOverlay(
                        bullet_path,
                        b_start,
                        b_end,
                        x + max(1, int(8 * inner_scale)),
                        y + bullet_top + bi * row_step,
                    )
                )

    if manifest.cta is not None:
        cta_img = cards.render_cta_png(manifest.cta.handle, manifest.cta.tagline)
        if scale != 1.0:
            cta_img = cta_img.resize(
                (_scale_int(cta_img.size[0], scale), _scale_int(cta_img.size[1], scale)),
                resample=Image.Resampling.LANCZOS,
            )
        cta_path = scratch / "manifest_cta.png"
        cta_img.save(cta_path)
        cta_start = resolve_cta_start(manifest)
        cta_y = int(1260 * scale)
        overlays.append(
            _TimedOverlay(
                cta_path,
                cta_start,
                reel_duration(manifest),
                _scale_int(60, scale),
                cta_y,
                fade_in_sec=manifest.cta.fade_in_sec,
            )
        )

    return overlays


def _overlay_active_at(t: float, item: _TimedOverlay) -> bool:
    return item.start <= t < item.end


def _overlay_alpha_factor(t: float, item: _TimedOverlay) -> float:
    if item.fade_in_sec <= 0:
        return 1.0
    if t < item.start:
        return 0.0
    if t >= item.start + item.fade_in_sec:
        return 1.0
    return max(0.0, (t - item.start) / item.fade_in_sec)


def _rasterize_overlay_alpha_mask(
    t: float,
    overlays: list[_TimedOverlay],
    manifest: ReelManifest,
    analysis: AnalysisResult,
    *,
    canvas_w: int,
    canvas_h: int,
) -> Image.Image:
    mask = Image.new("L", (canvas_w, canvas_h), 0)
    scale = canvas_w / 1080.0
    draw = ImageDraw.Draw(mask)
    for seg, out_start, out_end in output_timeline(manifest.segments):
        if not (out_start <= t < out_end):
            continue
        if seg.pip_position == "none":
            continue
        pip = cards.get_pip_rect(seg.pip_position)
        x1 = _scale_int(pip.x1, scale)
        y1 = _scale_int(pip.y1, scale)
        x2 = _scale_int(pip.x2, scale)
        y2 = _scale_int(pip.y2, scale)
        draw.rectangle([(x1, y1), (x2, y2)], fill=255)

    for placement in captions.active_caption_placements_at(
        t,
        manifest,
        analysis,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
    ):
        alpha = placement.image.split()[3]
        mask.paste(alpha, (placement.x, placement.y), alpha)

    for item in overlays:
        if not _overlay_active_at(t, item):
            continue
        if item.is_fullscreen_backdrop:
            continue
        rgba = Image.open(item.path).convert("RGBA")
        alpha = rgba.split()[3]
        factor = _overlay_alpha_factor(t, item)
        if factor < 1.0:
            alpha = alpha.point(lambda p, fade=factor: int(p * fade))
        mask.paste(alpha, (item.x, item.y), alpha)
    return mask


def export_preview_qa_overlay_masks(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    overlays: list[_TimedOverlay],
    preview_mp4: Path,
    *,
    canvas_w: int,
    canvas_h: int,
    cover_path: Path | None = None,
) -> Path:
    mask_dir = preview_mp4.parent / f"{preview_mp4.stem}_overlay_mask"
    mask_dir.mkdir(parents=True, exist_ok=True)
    timestamps = qa_timestamps_for_video(
        preview_mp4,
        manifest,
        analysis,
        cover_path=cover_path,
    )
    for label in QA_STRIP_LABELS:
        t = timestamps[label]
        alpha_mask = _rasterize_overlay_alpha_mask(
            t,
            overlays,
            manifest,
            analysis,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
        )
        alpha_mask.save(mask_dir / f"{label}.png")
    return mask_dir


def _apply_card_overlays(
    video_path: Path,
    manifest: ReelManifest,
    scratch: Path,
    *,
    canvas_w: int,
    canvas_h: int,
) -> Path:
    overlays = _collect_timed_overlays(
        manifest,
        scratch,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
    )
    if not overlays:
        return video_path

    out = scratch / "overlaid.mp4"
    total_dur = reel_duration(manifest)
    last = "[0:v]"
    filters: list[str] = []
    for idx, item in enumerate(overlays, start=1):
        label = f"[ov{idx}]"
        enable = f"between(t,{item.start:.3f},{item.end:.3f})"
        src_label = f"[{idx}:v]"
        if item.fade_in_sec > 0:
            faded = f"[ovfade{idx}]"
            filters.append(
                build_card_overlay_fade_filter(
                    src_label,
                    start=item.start,
                    fade_in_sec=item.fade_in_sec,
                    out_label=faded,
                )
            )
            src_label = faded
        shortest = ":shortest=1" if item.fade_in_sec > 0 else ""
        filters.append(
            f"{last}{src_label}overlay=x={item.x}:y={item.y}:enable='{enable}'"
            f"{shortest}{label}"
        )
        last = label

    argv: list[str] = ["ffmpeg", "-hide_banner", "-y", "-i", str(video_path)]
    for item in overlays:
        argv.extend(build_card_overlay_input_argv(item.path, item.fade_in_sec, total_dur))
    argv.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            last,
            "-map",
            "0:a",
            *_intermediate_video_argv(copy_audio=True),
            str(out),
        ]
    )
    _run_ffmpeg(argv, context="card overlays")
    return out


def _mux_av(
    video_path: Path,
    audio_path: Path,
    out_path: Path,
    *,
    mode: Literal["preview", "final"] = "final",
) -> None:
    preset = "veryfast" if mode == "preview" else "medium"
    crf = "20" if mode == "preview" else "17"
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
            "-preset",
            preset,
            "-crf",
            crf,
            "-pix_fmt",
            "yuv420p",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-movflags",
            "+faststart+write_colr",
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
    skip_qa: bool = False,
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
    _validate_reel_id(reel_id)
    work = work.resolve()
    export = export.resolve()
    reel_work = _reel_work_dir(work, reel_id)
    scratch = reel_work / "_render_tmp"
    if not scratch.resolve().is_relative_to(work):
        raise RenderError("render scratch path escapes work directory")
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
    timed_overlays = _collect_timed_overlays(
        manifest,
        scratch,
        canvas_w=target_w,
        canvas_h=target_h,
    )
    video = _apply_card_overlays(video, manifest, scratch, canvas_w=target_w, canvas_h=target_h)
    captioned = scratch / "captioned.mp4"
    captions.render_kinetic_captions(video, analysis, manifest, captioned)

    mastered = timeline_audio.assemble_voice_bus(
        manifest,
        analysis,
        segment_paths,
        scratch,
        sfx_cues=_voice_sfx_cues(manifest),
        sfx_dir=sfx,
    )

    if mode == "preview":
        preview_path = _safe_reel_artifact(work, reel_id, f"{reel_id}_preview.mp4")
        _mux_av(captioned, mastered, preview_path, mode="preview")
        mask_dir = export_preview_qa_overlay_masks(
            manifest,
            analysis,
            timed_overlays,
            preview_path,
            canvas_w=target_w,
            canvas_h=target_h,
        )
        qa_ig_mask: Path | None = None
        qa_passed: bool | None = None
        qa_violations: list[QaViolation] = []
        if skip_qa:
            qa_passed = True
        else:
            report = generate_qa_artifacts(
                preview_path,
                manifest,
                analysis,
                None,
                preview_path.parent,
                overlay_mask_dir=mask_dir,
            )
            qa_ig_mask = report.qa_ig_mask_path
            qa_passed = report.passed
            qa_violations = report.violations
        return RenderOutputs(
            reel_id=reel_id,
            preview_mp4=preview_path,
            final_mp4=None,
            srt=None,
            cards_txt=None,
            cover_jpg=None,
            work_dir=reel_work,
            qa_ig_mask_path=qa_ig_mask,
            qa_passed=qa_passed,
            qa_violations=qa_violations,
        )

    export.mkdir(parents=True, exist_ok=True)
    final_path = _safe_export_path(export, reel_id, f"{reel_id}_final.mp4")
    _mux_av(captioned, mastered, final_path, mode="final")
    words = captions.map_words_to_output_timeline(analysis, manifest)
    srt_path = captions.export_srt(
        words,
        _safe_export_path(export, reel_id, f"{reel_id}.srt"),
        manifest=manifest,
    )
    cards_path = captions.export_cards_txt(
        manifest, _safe_export_path(export, reel_id, f"{reel_id}_cards.txt")
    )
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
        cover_path = cards.render_cover_jpg(
            still,
            manifest.cover_frame.title,
            _safe_export_path(export, reel_id, f"{reel_id}_cover.jpg"),
        )

    return RenderOutputs(
        reel_id=reel_id,
        preview_mp4=None,
        final_mp4=final_path,
        srt=srt_path,
        cards_txt=cards_path,
        cover_jpg=cover_path,
        work_dir=reel_work,
    )