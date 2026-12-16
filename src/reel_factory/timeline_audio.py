"""Assemble timeline voice bus with J-cut offsets, then delegate mastering to media_prep."""

from __future__ import annotations

import subprocess
from pathlib import Path

from reel_factory.media_prep import PROXY_AUDIO_RATE, MediaPrepError, master_voice_audio
from reel_factory.schema import AnalysisResult, ReelManifest, SfxCue
from reel_factory.validator import output_timeline

_ASSEMBLE_TIMEOUT_SEC = 300


def _run_ffmpeg(argv: list[str], *, context: str) -> None:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=_ASSEMBLE_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaPrepError(f"{context} failed") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-400:]
        raise MediaPrepError(f"{context} failed: {tail}")


def assemble_voice_bus(
    manifest: ReelManifest,
    analysis: AnalysisResult,
    segment_av_paths: list[Path],
    work_tmp: Path,
    *,
    sfx_cues: list[SfxCue],
    sfx_dir: Path,
) -> Path:
    if len(segment_av_paths) != len(manifest.segments):
        raise ValueError("segment_av_paths length must match manifest.segments")

    work_tmp.mkdir(parents=True, exist_ok=True)
    timeline = output_timeline(manifest.segments)
    segment_wavs: list[tuple[Path, float]] = []
    for seg_idx, ((seg, out_start, _out_end), av_path) in enumerate(
        zip(timeline, segment_av_paths, strict=True)
    ):
        wav_path = work_tmp / f"seg_audio_{seg_idx:03d}.wav"
        probe = subprocess.run(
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
                str(av_path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        has_audio = bool((probe.stdout or "").strip())
        if has_audio:
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(av_path),
                    "-vn",
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    str(PROXY_AUDIO_RATE),
                    "-ac",
                    "2",
                    str(wav_path),
                ],
                context="extract segment audio",
            )
        else:
            duration = max(seg.end - seg.start, 0.01)
            _run_ffmpeg(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"anullsrc=channel_layout=stereo:sample_rate={PROXY_AUDIO_RATE}",
                    "-t",
                    f"{duration:.3f}",
                    "-acodec",
                    "pcm_s16le",
                    str(wav_path),
                ],
                context="silent segment audio",
            )

        audio_start = out_start
        if seg_idx > 0:
            audio_start = max(0.0, out_start - seg.j_cut_lead_sec)
        segment_wavs.append((wav_path, audio_start))

    total_dur = timeline[-1][2] if timeline else 0.0
    voice_bus = work_tmp / "voice_bus.wav"

    inputs: list[str] = []
    filters: list[str] = []
    for i, (wav, start) in enumerate(segment_wavs):
        inputs.extend(["-i", str(wav)])
        delay_ms = max(0, int(start * 1000))
        filters.append(
            f"[{i}:a]adelay={delay_ms}:all=1,apad=whole_dur={total_dur:.3f}[a{i}]"
        )
    if len(segment_wavs) == 1:
        filters[0] = filters[0].replace("[a0]", "[bus]")
    else:
        mix = "".join(f"[a{i}]" for i in range(len(segment_wavs)))
        filters.append(
            f"{mix}amix=inputs={len(segment_wavs)}:duration=longest:"
            f"dropout_transition=0:normalize=0[bus]"
        )

    argv = [
        "ffmpeg",
        "-hide_banner",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[bus]",
        str(voice_bus),
    ]
    _run_ffmpeg(argv, context="assemble voice bus")

    mastered = work_tmp / "voice_mastered.wav"
    master_voice_audio(voice_bus, mastered, sfx_cues, sfx_dir)
    return mastered