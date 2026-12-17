"""Offline tests for reel analysis pipeline."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from reel_factory.analyze import (
    FasterWhisperTranscriber,
    MlxWhisperTranscriber,
    _chin_metrics,
    _input_fingerprint,
    _resolve_output_dir,
    analyze_reel,
    detect_pauses,
    extract_wav_16k,
    select_transcriber,
)
from reel_factory.cli import app
from reel_factory.schema import AnalysisResult, PauseWindow, WordTiming

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
runner = CliRunner()


def _run_ffmpeg(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg fixture failed")


@pytest.fixture
def gap_wav(tmp_path: Path) -> Path:
    """Two tone bursts with ~0.6 s silence between."""
    out = tmp_path / "gap.wav"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.4",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=0.4",
            "-filter_complex",
            "[0:a][1:a][2:a]concat=n=3:v=0:a=1[aout]",
            "-map",
            "[aout]",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(out),
        ]
    )
    return out


def test_examples_reel2_still_parse() -> None:
    for name in ("reel2_sample_analysis.json",):
        data = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
        AnalysisResult.model_validate(data)


def test_detect_pauses_finds_06s_gap(gap_wav: Path) -> None:
    pauses = detect_pauses(gap_wav)
    assert pauses
    gap = pauses[0]
    assert gap.duration is not None
    assert gap.duration >= 0.35 - 0.05
    assert gap.duration == pytest.approx(gap.end - gap.start, abs=1e-4)
    assert gap.duration == round(gap.end - gap.start, 4)


def test_detect_pauses_trailing_silence_start(tmp_path: Path) -> None:
    wav = tmp_path / "trail.wav"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=300:duration=0.3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=0.5",
            "-filter_complex",
            "[0:a][1:a]concat=n=2:v=0:a=1[aout]",
            "-map",
            "[aout]",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(wav),
        ]
    )
    pauses = detect_pauses(wav, min_pause_sec=0.2, noise_db=-40.0)
    assert any(p.end >= 0.7 for p in pauses)


def test_extract_wav_16k_uses_ffmpeg(synthetic_av_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "audio.wav"
    with patch("reel_factory.analyze.subprocess.run") as run_mock:
        run_mock.return_value = subprocess.CompletedProcess([], 0, "", "")
        extract_wav_16k(synthetic_av_clip, out)
    argv = run_mock.call_args[0][0]
    assert argv[0] == "ffmpeg"
    assert "-ar" in argv and "16000" in argv
    assert str(synthetic_av_clip) in argv


class FakeTranscriber:
    calls = 0

    def transcribe(self, audio: Path) -> list[WordTiming]:
        type(self).calls += 1
        return [WordTiming(word="hello", start=0.1, end=0.4)]


class FakeChinDetector:
    calls = 0

    def detect_chin_y_samples(self, video_path: Path) -> list[float]:
        type(self).calls += 1
        return [800.0] * 20


def test_analyze_reel_writes_v3_json(
    synthetic_av_clip: Path,
    tmp_path: Path,
) -> None:
    raw_dir = tmp_path / "Raw"
    raw_dir.mkdir()
    clip = raw_dir / "talk.mp4"
    clip.write_bytes(synthetic_av_clip.read_bytes())
    work = tmp_path / "work"

    FakeTranscriber.calls = 0
    FakeChinDetector.calls = 0

    with (
        patch("reel_factory.analyze.extract_wav_16k", side_effect=lambda v, o: o),
        patch("reel_factory.analyze.detect_pauses") as pause_mock,
    ):
        pause_mock.return_value = [PauseWindow(start=0.5, end=1.0, duration=0.5)]
        result = analyze_reel(
            raw_dir,
            "demo",
            work_dir=work,
            force=True,
            transcriber=FakeTranscriber(),
            chin_detector=FakeChinDetector(),
        )

    assert result.schema_version == "3.0"
    assert result.words
    assert result.pauses[0].duration == 0.5
    assert result.face.frame_width == 1080
    assert result.face.frame_height == 1920
    assert result.face.chin_y_p95 is not None
    assert result.face.safe_y_min == pytest.approx(840.0)
    assert result.primary_clip.source_path
    assert result.input_fingerprint

    path = work / "demo" / "analysis.json"
    assert path.is_file()
    reparsed = AnalysisResult.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert reparsed.model_dump() == result.model_dump()


def test_analyze_cache_skips_backends(
    synthetic_av_clip: Path,
    tmp_path: Path,
) -> None:
    raw_dir = tmp_path / "Raw"
    raw_dir.mkdir()
    clip = raw_dir / "talk.mp4"
    clip.write_bytes(synthetic_av_clip.read_bytes())
    work = tmp_path / "work"

    FakeTranscriber.calls = 0
    FakeChinDetector.calls = 0

    with (
        patch("reel_factory.analyze.extract_wav_16k", side_effect=lambda v, o: o),
        patch("reel_factory.analyze.detect_pauses", return_value=[]),
    ):
        first = analyze_reel(
            raw_dir,
            "demo",
            work_dir=work,
            force=True,
            transcriber=FakeTranscriber(),
            chin_detector=FakeChinDetector(),
        )
        calls_after_first = FakeTranscriber.calls
        second = analyze_reel(
            raw_dir,
            "demo",
            work_dir=work,
            force=False,
            transcriber=FakeTranscriber(),
            chin_detector=FakeChinDetector(),
        )

    assert FakeTranscriber.calls == calls_after_first
    assert second == first


def test_fingerprint_ignores_sibling_txt(synthetic_av_clip: Path, tmp_path: Path) -> None:
    raw_dir = tmp_path / "Raw"
    raw_dir.mkdir()
    clip = raw_dir / "talk.mp4"
    clip.write_bytes(synthetic_av_clip.read_bytes())
    fp1 = _input_fingerprint(raw_dir, clip)
    (raw_dir / "concept.txt").write_text("changed", encoding="utf-8")
    fp2 = _input_fingerprint(raw_dir, clip)
    assert fp1 == fp2


def test_chin_y_p95_high_outlier_resistance() -> None:
    samples = [800.0] * 20 + [1700.0]
    face = _chin_metrics(samples)
    assert face.chin_y_p95 is not None
    assert face.chin_y_p95 < 900


def test_safe_y_min_clamped_250_and_1480() -> None:
    low = _chin_metrics([100.0] * 10)
    assert low.safe_y_min == 250.0
    high = _chin_metrics([2000.0] * 10)
    assert high.safe_y_min == 1480.0


def test_faster_whisper_accepts_ndarray_not_mp4(tmp_path: Path) -> None:
    wav = tmp_path / "tiny.wav"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.2",
            str(wav),
        ]
    )
    model = MagicMock()
    segment = MagicMock()
    segment.words = []
    model.transcribe.return_value = ([segment], None)
    with patch("faster_whisper.WhisperModel", return_value=model):
        transcriber = FasterWhisperTranscriber()
        transcriber.transcribe(wav)
    passed = model.transcribe.call_args[0][0]
    assert hasattr(passed, "dtype")
    assert str(wav).endswith(".wav")
    for arg in model.transcribe.call_args[0]:
        assert not str(arg).endswith(".mp4")


def test_mlx_repo_defaults() -> None:
    with (
        patch("reel_factory.analyze.importlib.util.find_spec", return_value=None),
        patch("faster_whisper.WhisperModel") as whisper_ctor,
    ):
        backend = select_transcriber()
    assert backend.__class__.__name__ == "FasterWhisperTranscriber"
    whisper_ctor.assert_called()

    fake_mlx = MagicMock()
    with (
        patch("reel_factory.analyze.sys.platform", "darwin"),
        patch("reel_factory.analyze.platform_machine_arm64", return_value=True),
        patch("reel_factory.analyze.importlib.util.find_spec", return_value=object()),
        patch.dict("sys.modules", {"mlx_whisper": fake_mlx}),
    ):
        mlx_backend = select_transcriber()
    assert isinstance(mlx_backend, MlxWhisperTranscriber)
    assert mlx_backend._repo == "mlx-community/whisper-large-v3-turbo"

    fake_mlx.transcribe.side_effect = [
        RuntimeError("primary repo unavailable"),
        {
            "segments": [
                {
                    "words": [
                        {"word": "hello", "start": 0.0, "end": 0.5},
                    ]
                }
            ]
        },
    ]
    wav = Path("/tmp/fake.wav")
    words = mlx_backend.transcribe(wav)
    assert mlx_backend._repo == "mlx-community/whisper-base-mlx"
    assert words[0].word == "hello"
    assert fake_mlx.transcribe.call_args_list[0].kwargs["path_or_hf_repo"] == (
        "mlx-community/whisper-large-v3-turbo"
    )
    assert fake_mlx.transcribe.call_args_list[1].kwargs["path_or_hf_repo"] == (
        "mlx-community/whisper-base-mlx"
    )


def test_resolve_output_dir_rejects_path_traversal(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    assert _resolve_output_dir(work, "reel-a").name == "reel-a"
    with pytest.raises(ValueError):
        _resolve_output_dir(work, "../../outside")
    with pytest.raises(ValueError):
        _resolve_output_dir(work, "/tmp/evil")
    with pytest.raises(ValueError):
        _resolve_output_dir(work, "")


def test_select_primary_clip_longest(tmp_path: Path, synthetic_av_clip: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    short = raw / "a_short.mp4"
    short.write_bytes(synthetic_av_clip.read_bytes())
    long = raw / "b_long.mp4"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=4:size=320x240:rate=24",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(long),
        ]
    )
    from reel_factory.analyze import _select_primary_clip

    assert _select_primary_clip(raw) == long


def test_cli_analyze_invokes_analyze_reel(synthetic_av_clip: Path, tmp_path: Path) -> None:
    raw_dir = tmp_path / "Raw"
    raw_dir.mkdir()
    (raw_dir / "clip.mp4").write_bytes(synthetic_av_clip.read_bytes())
    with (
        patch("reel_factory.cli.shutil.which", return_value="/usr/bin/ffmpeg"),
        patch("reel_factory.cli.analyze_reel") as analyze_mock,
    ):
        analyze_mock.return_value = MagicMock()
        result = runner.invoke(
            app,
            ["analyze", "--raw", str(raw_dir), "--reel-id", "x", "--force"],
        )
    assert result.exit_code == 0
    analyze_mock.assert_called_once()