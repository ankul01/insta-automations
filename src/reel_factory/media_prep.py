"""Media proxy normalization, speaker trim, voice mastering, and A/V concat."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from rich.console import Console

from reel_factory.schema import SfxCue, SourceClipInfo

PROXY_NORM_VERSION = "rf02-v2"
HDR_TRANSFERS = frozenset({"arib-std-b67", "smpte2084"})
_SFX_KIND_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")
LIP_SYNC_MAX_DELTA_SEC = 0.04
PROXY_AUDIO_RATE = 48000
PROXY_AUDIO_CHANNELS = 2
ALIMITER_LINEAR = 0.841

PROBE_TIMEOUT_SEC = 60
TRIM_AUDIO_TIMEOUT_SEC = 120
NORMALIZE_TIMEOUT_SEC = 300

_console = Console(stderr=True)


class MediaPrepError(RuntimeError):
    """Raised when media probing or FFmpeg processing fails."""


def _denoise_voice(_filter_chain_input_label: str) -> str:
    """Append FFmpeg denoise; tests may patch this hook."""
    return "afftdn=nf=-25"


def _ensure_ffmpeg_tools() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise MediaPrepError("ffmpeg and ffprobe must be on PATH")


def _run_subprocess(
    argv: list[str],
    *,
    timeout_sec: int,
    context: str,
) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaPrepError(f"{context} failed") from exc
    if proc.returncode != 0:
        err_lines = [line for line in (proc.stderr or "").splitlines() if line.strip()]
        stderr_tail = "\n".join(err_lines[-4:])
        if stderr_tail:
            stderr_tail = stderr_tail[-400:]
        detail = f"{context} failed"
        if stderr_tail:
            detail = f"{detail}: {stderr_tail}"
        raise MediaPrepError(detail)
    return proc


def _ffmpeg_has_filter(name: str) -> bool:
    _ensure_ffmpeg_tools()
    proc = _run_subprocess(
        ["ffmpeg", "-hide_banner", "-filters"],
        timeout_sec=PROBE_TIMEOUT_SEC,
        context="ffmpeg -filters",
    )
    return f" {name} " in proc.stdout or proc.stdout.strip().startswith(name)


def _parse_fps(rate: str | None) -> float | None:
    if not rate or rate in {"0/0", "N/A"}:
        return None
    if "/" in rate:
        num_s, den_s = rate.split("/", 1)
        den = float(den_s)
        if den == 0:
            return None
        return float(num_s) / den
    try:
        return float(rate)
    except ValueError:
        return None


def probe_media(path: Path) -> SourceClipInfo:
    """Probe container/streams and return normalized SourceClipInfo."""
    _ensure_ffmpeg_tools()
    src = Path(path)
    if not src.is_file():
        raise MediaPrepError("source media not found")

    proc = _run_subprocess(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(src),
        ],
        timeout_sec=PROBE_TIMEOUT_SEC,
        context="ffprobe",
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise MediaPrepError("ffprobe returned invalid JSON") from exc

    streams = payload.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise MediaPrepError("no video stream found")

    fmt = payload.get("format") or {}
    duration_raw = video.get("duration") or fmt.get("duration")
    if duration_raw is None:
        raise MediaPrepError("could not determine duration")
    duration = float(duration_raw)

    width = int(video.get("width", 0))
    height = int(video.get("height", 0))
    fps = _parse_fps(video.get("avg_frame_rate")) or _parse_fps(video.get("r_frame_rate"))

    tags = video.get("tags") or {}
    color_transfer = (
        video.get("color_transfer")
        or video.get("color_trc")
        or tags.get("color_transfer")
        or tags.get("color_trc")
    )

    is_hdr = bool(color_transfer in HDR_TRANSFERS)

    return SourceClipInfo(
        source_path=str(src),
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        color_transfer=color_transfer,
        is_hdr=is_hdr,
    )


def _proxy_cache_key(src: Path, target_short_edge: int | None) -> str:
    with src.open("rb") as handle:
        file_hash = hashlib.file_digest(handle, "sha256")
    hasher = hashlib.sha256()
    hasher.update(file_hash.digest())
    hasher.update(PROXY_NORM_VERSION.encode())
    hasher.update(repr(target_short_edge).encode())
    return hasher.hexdigest()


def _stream_has_audio(path: Path) -> bool:
    proc = _run_subprocess(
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
        timeout_sec=PROBE_TIMEOUT_SEC,
        context="ffprobe audio",
    )
    return bool((proc.stdout or "").strip())


def _build_normalize_vf(
    info: SourceClipInfo,
    *,
    target_short_edge: int | None,
) -> str:
    parts: list[str] = []
    use_hdr_chain = info.is_hdr and _ffmpeg_has_filter("zscale")
    if info.is_hdr and not use_hdr_chain:
        _console.print(
            "[yellow]HDR source without zscale; proxy uses SDR yuv420p + bt709 tags only[/yellow]"
        )

    if use_hdr_chain:
        parts.append(
            "zscale=t=linear:npl=100,format=gbrpf32le,tonemap=hable,"
            "zscale=p=bt709:t=bt709:m=bt709:r=tv,format=yuv420p"
        )
    else:
        parts.append(
            "format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:"
            "colorspace=bt709:range=tv"
        )

    parts.append("fps=30")

    if (
        target_short_edge is not None
        and info.width
        and info.height
        and min(info.width, info.height) < target_short_edge
    ):
        if info.height > info.width:
            parts.append(f"scale={target_short_edge}:-2:flags=lanczos")
        else:
            parts.append(f"scale=-2:{target_short_edge}:flags=lanczos")
        parts.append("unsharp=5:5:0.45:5:5:0.0")

    parts.append("setsar=1")
    return ",".join(parts)


def normalize_to_proxy(
    src: Path,
    cache_dir: Path | None = None,
    *,
    target_short_edge: int | None = None,
) -> Path:
    """Normalize source media to a cached 30fps BT.709 stereo proxy."""
    _ensure_ffmpeg_tools()
    source = Path(src)
    if not source.is_file():
        raise MediaPrepError("source media not found")

    cache_root = Path(cache_dir or Path(".cache/proxies"))
    cache_root.mkdir(parents=True, exist_ok=True)

    digest = _proxy_cache_key(source, target_short_edge)
    final_path = cache_root / f"{digest}.mp4"
    if final_path.is_file():
        return final_path

    tmp_path = cache_root / f"{digest}.tmp.mp4"
    if tmp_path.is_file():
        try:
            tmp_path.unlink()
        except OSError:
            pass

    info = probe_media(source)
    vf = _build_normalize_vf(info, target_short_edge=target_short_edge)
    has_audio = _stream_has_audio(source)

    argv: list[str] = ["ffmpeg", "-hide_banner", "-y", "-i", str(source)]
    if not has_audio:
        argv.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate={PROXY_AUDIO_RATE}",
            ]
        )

    argv.extend(["-vf", vf])
    if has_audio:
        argv.extend(["-map", "0:v:0", "-map", "0:a:0"])
    else:
        argv.extend(["-map", "0:v:0", "-map", "1:a:0", "-shortest"])

    argv.extend(
        [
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
            "-bsf:v",
            "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
            "-movflags",
            "+write_colr",
            "-c:a",
            "aac",
            "-ar",
            str(PROXY_AUDIO_RATE),
            "-ac",
            str(PROXY_AUDIO_CHANNELS),
            str(tmp_path),
        ]
    )

    try:
        _run_subprocess(argv, timeout_sec=NORMALIZE_TIMEOUT_SEC, context="normalize_to_proxy")
        os.replace(tmp_path, final_path)
    except MediaPrepError:
        if tmp_path.is_file():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return final_path


def prep_speaker_av(
    proxy_path: Path,
    output_path: Path,
    *,
    start: float,
    end: float,
) -> Path:
    """Trim a normalized proxy to [start, end) with locked A/V."""
    if start < 0:
        raise ValueError("start must be non-negative")
    if end <= start:
        raise ValueError("end must be greater than start")

    _ensure_ffmpeg_tools()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    vf = (
        f"[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,fps=30,"
        f"format=yuv420p,setsar=1[v]"
    )
    af = (
        f"[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,"
        f"aresample={PROXY_AUDIO_RATE},aformat=channel_layouts=stereo[a]"
    )
    filter_complex = f"{vf};{af}"

    argv = [
        "ffmpeg",
        "-hide_banner",
        "-y",
        "-i",
        str(proxy_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+write_colr",
        "-c:a",
        "aac",
        "-ar",
        str(PROXY_AUDIO_RATE),
        "-ac",
        str(PROXY_AUDIO_CHANNELS),
        str(out),
    ]
    _run_subprocess(argv, timeout_sec=TRIM_AUDIO_TIMEOUT_SEC, context="prep_speaker_av")
    return out


def _probe_audio_duration(path: Path) -> float:
    proc = _run_subprocess(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout_sec=PROBE_TIMEOUT_SEC,
        context="ffprobe duration",
    )
    return float((proc.stdout or "0").strip())


def _voice_pre_loudnorm_filters(denoise: str) -> list[str]:
    return [
        "highpass=f=80",
        denoise,
        "acompressor=threshold=-18dB:ratio=3:attack=5:release=50",
    ]


def _loudnorm_first_pass(voice_wav: Path, *, denoise: str) -> dict[str, str]:
    pre_chain = ",".join(_voice_pre_loudnorm_filters(denoise))
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        str(voice_wav),
        "-af",
        f"{pre_chain},loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    proc = _run_subprocess(
        argv,
        timeout_sec=TRIM_AUDIO_TIMEOUT_SEC,
        context="loudnorm pass 1",
    )
    combined = (proc.stderr or "") + (proc.stdout or "")
    match = re.search(r"\{[\s\S]*?\}", combined)
    if not match:
        raise MediaPrepError("loudnorm pass 1 JSON not found")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise MediaPrepError("loudnorm pass 1 JSON invalid") from exc
    return {k: str(v) for k, v in payload.items()}


def _resolve_sfx_path(sfx_dir: Path, kind: str) -> Path:
    if not _SFX_KIND_PATTERN.fullmatch(kind):
        raise MediaPrepError("invalid SFX kind")
    root = sfx_dir.resolve()
    sfx_path = (root / f"{kind}.wav").resolve()
    if not sfx_path.is_relative_to(root):
        raise MediaPrepError("SFX path escapes sfx_dir")
    if not sfx_path.is_file():
        raise MediaPrepError(f"SFX file missing: {sfx_path}")
    return sfx_path


def _resolve_denoise_filter() -> str:
    try:
        return _denoise_voice("voice")
    except Exception as exc:  # noqa: BLE001 — injected hook may raise arbitrarily
        _console.print(f"[yellow]denoise hook failed ({exc}); using afftdn fallback[/yellow]")
        return "afftdn=nf=-25"


def master_voice_audio(
    voice_wav: Path,
    output_wav: Path,
    sfx_cues: list[SfxCue],
    sfx_dir: Path,
) -> Path:
    """Master narration with denoise, compression, loudnorm, optional SFX, and limiter."""
    _ensure_ffmpeg_tools()
    voice = Path(voice_wav)
    out = Path(output_wav)
    out.parent.mkdir(parents=True, exist_ok=True)

    duration = _probe_audio_duration(voice)
    denoise = _resolve_denoise_filter()

    fade_filters: list[str] = []
    if duration >= 0.05:
        fade_out_d = min(0.025, duration / 2)
        fade_out_start = max(0.0, duration - fade_out_d)
        fade_filters.append(f"afade=t=out:st={fade_out_start}:d={fade_out_d}")

    loudnorm_stats = _loudnorm_first_pass(voice, denoise=denoise)
    loudnorm_second = (
        "loudnorm=I=-14:TP=-1.5:LRA=11"
        f":measured_I={loudnorm_stats['input_i']}"
        f":measured_TP={loudnorm_stats['input_tp']}"
        f":measured_LRA={loudnorm_stats['input_lra']}"
        f":measured_thresh={loudnorm_stats['input_thresh']}"
        f":offset={loudnorm_stats['target_offset']}"
        ":linear=true"
    )

    voice_chain = [
        *_voice_pre_loudnorm_filters(denoise),
        loudnorm_second,
        "aformat=sample_rates=48000:channel_layouts=stereo",
        *fade_filters,
    ]

    argv: list[str] = ["ffmpeg", "-hide_banner", "-y", "-i", str(voice)]
    for cue in sfx_cues:
        sfx_path = _resolve_sfx_path(sfx_dir, cue.kind)
        argv.extend(["-i", str(sfx_path)])

    if sfx_cues:
        parts: list[str] = []
        parts.append(f"[0:a]{','.join(voice_chain)}[voice]")
        for idx, cue in enumerate(sfx_cues, start=1):
            delay_ms = int(cue.at_sec * 1000)
            parts.append(
                f"[{idx}:a]adelay={delay_ms}:all=1,volume={cue.gain_db}dB,"
                f"aformat=sample_rates=48000:channel_layouts=stereo[sfx{idx}]"
            )
        mix_inputs = "[voice]" + "".join(f"[sfx{i}]" for i in range(1, len(sfx_cues) + 1))
        parts.append(
            f"{mix_inputs}amix=inputs={len(sfx_cues) + 1}:duration=first:normalize=0[mixed]"
        )
        parts.append(f"[mixed]alimiter=limit={ALIMITER_LINEAR}:level=false[aout]")
        filter_complex = ";".join(parts)
        argv.extend(["-filter_complex", filter_complex, "-map", "[aout]"])
    else:
        argv.extend(["-af", f"{','.join(voice_chain)},alimiter=limit={ALIMITER_LINEAR}:level=false"])

    argv.extend(["-ar", str(PROXY_AUDIO_RATE), "-ac", str(PROXY_AUDIO_CHANNELS), str(out)])
    _run_subprocess(argv, timeout_sec=TRIM_AUDIO_TIMEOUT_SEC, context="master_voice_audio")
    return out


def concat_av_segments(segment_paths: list[Path], output_path: Path) -> Path:
    """Concatenate normalized proxy segments with matched A/V format."""
    if not segment_paths:
        raise ValueError("segment_paths must not be empty")

    _ensure_ffmpeg_tools()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    n = len(segment_paths)
    argv: list[str] = ["ffmpeg", "-hide_banner", "-y"]
    for path in segment_paths:
        argv.extend(["-i", str(path)])

    segments: list[str] = []
    for i in range(n):
        segments.append(f"[{i}:v]setsar=1,fps=30,format=yuv420p[v{i}]")
        segments.append(
            f"[{i}:a]aresample={PROXY_AUDIO_RATE},aformat=channel_layouts=stereo[a{i}]"
        )
    concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
    segments.append(f"{concat_in}concat=n={n}:v=1:a=1[vout][aout]")
    filter_complex = ";".join(segments)

    argv.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+write_colr",
            "-c:a",
            "aac",
            "-ar",
            str(PROXY_AUDIO_RATE),
            "-ac",
            str(PROXY_AUDIO_CHANNELS),
            str(out),
        ]
    )
    _run_subprocess(argv, timeout_sec=NORMALIZE_TIMEOUT_SEC, context="concat_av_segments")
    return out