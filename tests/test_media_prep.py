"""Tests for media_prep proxy normalization and audio mastering."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from reel_factory import media_prep
from reel_factory.cli import app
from reel_factory.media_prep import (
    LIP_SYNC_MAX_DELTA_SEC,
    MediaPrepError,
    _resolve_sfx_path,
    concat_av_segments,
    master_voice_audio,
    normalize_to_proxy,
    prep_speaker_av,
    probe_media,
)
from reel_factory.schema import SfxCue

_UNSAFE_SFX_KIND = "../../../etc/passwd"

runner = CliRunner()


def _ffprobe_field(path: Path, entries: str, *, stream: str = "v:0") -> str:
    argv = [
        "ffprobe",
        "-v",
        "quiet",
    ]
    if entries.startswith("stream="):
        argv.extend(["-select_streams", stream])
    argv.extend(
        [
            "-show_entries",
            entries,
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
    )
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return (proc.stdout or "").strip()


def _video_wh(path: Path) -> tuple[int, int]:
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
    w_h = (proc.stdout or "").strip().split(",")
    return int(w_h[0]), int(w_h[1])


def _stream_count(path: Path, codec_type: str) -> int:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-select_streams",
            f"{codec_type[0]}",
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
    return len([line for line in (proc.stdout or "").splitlines() if line.strip()])


def _measure_lufs(wav_path: Path) -> float:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(wav_path),
            "-af",
            "loudnorm=I=-14:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    match = re.search(r"\{[\s\S]*\}", proc.stderr)
    assert match, "loudnorm measurement JSON missing"
    import json

    payload = json.loads(match.group(0))
    return float(payload["input_i"])


def test_probe_media_sdr(synthetic_av_clip: Path) -> None:
    info = probe_media(synthetic_av_clip)
    assert info.width == 640
    assert info.height == 360
    assert info.duration == pytest.approx(2.0, abs=0.05)
    assert info.fps == pytest.approx(24.0, abs=0.1)
    assert info.is_hdr is False


def test_probe_media_hdr(synthetic_hdr_clip: Path) -> None:
    info = probe_media(synthetic_hdr_clip)
    assert info.color_transfer == "smpte2084"
    assert info.is_hdr is True


def test_probe_media_invalid_path(tmp_path: Path) -> None:
    with pytest.raises(MediaPrepError):
        probe_media(tmp_path / "missing.mp4")


def test_normalize_to_proxy_cache_and_metadata(
    synthetic_av_clip: Path,
    tmp_media_dir: Path,
) -> None:
    cache = tmp_media_dir / "cache"
    first = normalize_to_proxy(synthetic_av_clip, cache)
    assert first.is_file()
    assert not list(cache.glob("*.tmp.mp4"))

    mtime_first = first.stat().st_mtime_ns
    second = normalize_to_proxy(synthetic_av_clip, cache)
    assert second == first
    assert second.stat().st_mtime_ns == mtime_first

    assert _ffprobe_field(first, "stream=avg_frame_rate") == "30/1"
    assert _ffprobe_field(first, "stream=pix_fmt") == "yuv420p"
    assert _ffprobe_field(first, "stream=color_primaries") == "bt709"
    assert _stream_count(first, "audio") == 1


def test_normalize_audio_less_source(synthetic_video_only: Path, tmp_media_dir: Path) -> None:
    proxy = normalize_to_proxy(synthetic_video_only, tmp_media_dir / "cache")
    assert _stream_count(proxy, "audio") == 1
    rate = _ffprobe_field(proxy, "stream=sample_rate", stream="a:0")
    assert rate == "48000"


def test_normalize_portrait_target_short_edge(
    synthetic_portrait_clip: Path,
    tmp_media_dir: Path,
) -> None:
    proxy = normalize_to_proxy(
        synthetic_portrait_clip,
        tmp_media_dir / "cache",
        target_short_edge=1080,
    )
    width, height = _video_wh(proxy)
    assert width == 1080
    assert height == 1920


def test_hdr_without_zscale_uses_format_only(
    synthetic_hdr_clip: Path,
    tmp_media_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media_prep, "_ffmpeg_has_filter", lambda name: False)
    proxy = normalize_to_proxy(synthetic_hdr_clip, tmp_media_dir / "cache")
    assert proxy.is_file()
    assert _ffprobe_field(proxy, "stream=color_transfer") == "bt709"


def test_prep_speaker_av_rejects_negative_start(synthetic_av_clip: Path, tmp_media_dir: Path) -> None:
    proxy = normalize_to_proxy(synthetic_av_clip, tmp_media_dir / "cache")
    with pytest.raises(ValueError, match="start must be non-negative"):
        prep_speaker_av(proxy, tmp_media_dir / "bad.mp4", start=-0.1, end=1.0)


def test_resolve_sfx_path_rejects_symlink_escape(tmp_path: Path) -> None:
    sfx_dir = tmp_path / "sfx"
    sfx_dir.mkdir()
    escaped = tmp_path / "escaped.wav"
    escaped.write_bytes(b"\x00")
    (sfx_dir / "whoosh.wav").symlink_to(escaped)
    with pytest.raises(MediaPrepError, match="escapes sfx_dir"):
        _resolve_sfx_path(sfx_dir, "whoosh")


def test_prep_speaker_av_av_lock(synthetic_av_clip: Path, tmp_media_dir: Path) -> None:
    proxy = normalize_to_proxy(synthetic_av_clip, tmp_media_dir / "cache")
    out = tmp_media_dir / "trim.mp4"
    prep_speaker_av(proxy, out, start=0.25, end=1.25)
    v_dur = float(_ffprobe_field(out, "format=duration"))
    a_dur = float(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(out),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        ).stdout.strip()
    )
    assert abs(v_dur - a_dur) <= LIP_SYNC_MAX_DELTA_SEC


def test_master_voice_audio_lufs_and_limiter(
    narration_wav: Path,
    sfx_wav_dir: Path,
    tmp_media_dir: Path,
) -> None:
    out = tmp_media_dir / "mastered.wav"
    cues = [SfxCue(at_sec=0.5, kind="pop", gain_db=-20.0)]
    master_voice_audio(narration_wav, out, cues, sfx_wav_dir)
    lufs = _measure_lufs(out)
    assert lufs == pytest.approx(-14.0, abs=1.5)
    assert _ffprobe_field(out, "stream=sample_rate", stream="a:0") == "48000"
    assert _stream_count(out, "audio") == 1


def test_resolve_sfx_path_rejects_symlink_outside_dir(
    sfx_wav_dir: Path,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"RIFF")
    link = sfx_wav_dir / "escape.wav"
    link.symlink_to(outside)
    with pytest.raises(MediaPrepError, match="escapes sfx_dir"):
        _resolve_sfx_path(sfx_wav_dir, "escape")


def test_master_voice_audio_rejects_unsafe_sfx_kind(
    narration_wav: Path,
    sfx_wav_dir: Path,
    tmp_media_dir: Path,
) -> None:
    unsafe = SfxCue.model_construct(at_sec=0.5, kind=_UNSAFE_SFX_KIND, gain_db=-20.0)
    out = tmp_media_dir / "unsafe.wav"
    with pytest.raises(MediaPrepError, match="invalid SFX kind"):
        master_voice_audio(narration_wav, out, [unsafe], sfx_wav_dir)


def test_master_voice_audio_no_sfx(
    narration_wav: Path,
    sfx_wav_dir: Path,
    tmp_media_dir: Path,
) -> None:
    out = tmp_media_dir / "voice_only.wav"
    master_voice_audio(narration_wav, out, [], sfx_wav_dir)
    assert out.is_file()


def test_denoise_hook_injection(narration_wav: Path, sfx_wav_dir: Path, tmp_media_dir: Path) -> None:
    captured: list[str] = []

    def fake_denoise(_label: str) -> str:
        captured.append("called")
        return "highpass=f=100"

    with patch.object(media_prep, "_denoise_voice", fake_denoise):
        out = tmp_media_dir / "hook.wav"
        master_voice_audio(narration_wav, out, [], sfx_wav_dir)
    assert captured == ["called"]


def test_denoise_hook_failure_falls_back(
    narration_wav: Path,
    sfx_wav_dir: Path,
    tmp_media_dir: Path,
) -> None:
    def boom(_label: str) -> str:
        raise RuntimeError("hook broke")

    with patch.object(media_prep, "_denoise_voice", boom):
        out = tmp_media_dir / "fallback.wav"
        master_voice_audio(narration_wav, out, [], sfx_wav_dir)
    assert out.is_file()


def test_concat_av_segments_three_clips(
    synthetic_av_clip: Path,
    synthetic_video_only: Path,
    tmp_media_dir: Path,
) -> None:
    cache = tmp_media_dir / "cache"
    seg_a = normalize_to_proxy(synthetic_av_clip, cache)
    seg_b = normalize_to_proxy(synthetic_video_only, cache)
    seg_c = normalize_to_proxy(synthetic_av_clip, cache)

    trimmed = tmp_media_dir / "seg.mp4"
    prep_speaker_av(seg_a, trimmed, start=0.0, end=0.5)

    out = tmp_media_dir / "concat.mp4"
    concat_av_segments([trimmed, seg_b, seg_c], out)

    expected = 0.5 + probe_media(seg_b).duration + probe_media(seg_c).duration
    actual = float(_ffprobe_field(out, "format=duration"))
    assert actual == pytest.approx(expected, abs=0.05)


def test_no_drawtext_in_filter_strings() -> None:
    source = (
        Path(__file__).resolve().parent.parent / "src" / "reel_factory" / "media_prep.py"
    ).read_text(encoding="utf-8")
    assert "drawtext" not in source


def test_cli_prep_target_short_edge_option(synthetic_portrait_clip: Path, tmp_media_dir: Path) -> None:
    result = runner.invoke(
        app,
        [
            "prep",
            "--input",
            str(synthetic_portrait_clip),
            "--cache-dir",
            str(tmp_media_dir / "cli_cache"),
            "--target-short-edge",
            "1080",
        ],
    )
    assert result.exit_code == 0
    assert "Proxy prep" in result.stdout
    assert "540×960" in result.stdout
    proxies = list((tmp_media_dir / "cli_cache").glob("*.mp4"))
    assert len(proxies) == 1
    width, height = _video_wh(proxies[0])
    assert (width, height) == (1080, 1920)


def test_concat_empty_raises() -> None:
    with pytest.raises(ValueError):
        concat_av_segments([], Path("/tmp/out.mp4"))