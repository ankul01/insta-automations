"""Local reel analysis: WAV extract, pause detection, transcription, chin metrics."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np
import soundfile as sf
from pydantic import ValidationError

from reel_factory.media_prep import MediaPrepError, probe_media
from reel_factory.schema import (
    AnalysisResult,
    FaceMetrics,
    PauseWindow,
    SourceClipInfo,
    WordTiming,
)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
EXTRACT_WAV_TIMEOUT_SEC = 120
SILENCE_DETECT_TIMEOUT_SEC = 60
FACE_LANDMARKER_DOWNLOAD_TIMEOUT_SEC = 60
FACE_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
FACE_LANDMARKER_PATH = Path(".cache/models/face_landmarker.task")
FACE_LANDMARKER_DOWNLOAD_TIMEOUT_SEC = 60

_SILENCE_START = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([0-9.]+)")


def _ensure_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg must be on PATH")


def extract_wav_16k(video_path: Path, out_wav: Path) -> Path:
    """Extract mono 16 kHz PCM WAV from a video file."""
    _ensure_ffmpeg()
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=EXTRACT_WAV_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("extract_wav_16k failed") from exc
    if proc.returncode != 0:
        stderr = (proc.stderr or "")[-400:]
        raise RuntimeError(f"extract_wav_16k failed: {stderr}")
    return out_wav


def _wav_duration_sec(wav_path: Path) -> float:
    try:
        info = sf.info(str(wav_path))
        return float(info.duration)
    except (OSError, RuntimeError, sf.LibsndfileError):
        pass
    try:
        probed = probe_media(wav_path)
        return probed.duration
    except MediaPrepError:
        return 0.0


def detect_pauses(
    wav_path: Path,
    *,
    min_pause_sec: float = 0.35,
    noise_db: float = -32.0,
) -> list[PauseWindow]:
    """Detect silent gaps in a WAV using FFmpeg silencedetect."""
    _ensure_ffmpeg()
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        str(wav_path),
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_pause_sec}",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=SILENCE_DETECT_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("detect_pauses failed") from exc
    if proc.returncode != 0:
        stderr = (proc.stderr or "")[-400:]
        raise RuntimeError(f"detect_pauses failed: {stderr}")

    log = (proc.stderr or "") + (proc.stdout or "")
    events: list[tuple[str, float]] = []
    for line in log.splitlines():
        start_m = _SILENCE_START.search(line)
        if start_m:
            try:
                events.append(("start", float(start_m.group(1))))
            except ValueError:
                continue
        end_m = _SILENCE_END.search(line)
        if end_m:
            try:
                events.append(("end", float(end_m.group(1))))
            except ValueError:
                continue

    pauses: list[PauseWindow] = []
    open_start: float | None = None
    for kind, t in events:
        if kind == "start":
            open_start = t
        elif kind == "end" and open_start is not None:
            pauses.append(_pause_window(open_start, t))
            open_start = None

    if open_start is not None:
        end_t = _wav_duration_sec(wav_path)
        if end_t > open_start:
            pauses.append(_pause_window(open_start, end_t))

    pauses.sort(key=lambda p: p.start)
    return pauses


def _pause_window(start: float, end: float) -> PauseWindow:
    return PauseWindow(
        start=start,
        end=end,
        duration=round(end - start, 4),
    )


@runtime_checkable
class Transcriber(Protocol):
    def transcribe(self, audio: Path) -> list[WordTiming]: ...


class FasterWhisperTranscriber:
    """faster-whisper backend; transcribes float32 ndarray only (never raw video)."""

    def __init__(self) -> None:
        from faster_whisper import WhisperModel

        self._model_name = "large-v3-turbo"
        try:
            self._model = WhisperModel(self._model_name)
        except (OSError, RuntimeError, ValueError):
            self._model_name = "base"
            self._model = WhisperModel(self._model_name)

    def transcribe(self, audio: Path) -> list[WordTiming]:
        from faster_whisper import WhisperModel

        data, _samplerate = sf.read(str(audio), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        array = np.asarray(data, dtype=np.float32).reshape(-1)

        try:
            segments, _info = self._model.transcribe(
                array,
                word_timestamps=True,
                language=None,
            )
        except (OSError, RuntimeError, ValueError):
            self._model_name = "base"
            self._model = WhisperModel(self._model_name)
            segments, _info = self._model.transcribe(
                array,
                word_timestamps=True,
                language=None,
            )

        words: list[WordTiming] = []
        for segment in segments:
            if segment.words:
                for w in segment.words:
                    text = w.word.strip()
                    if not text:
                        continue
                    words.append(
                        WordTiming(word=text, start=float(w.start), end=float(w.end))
                    )
        return words


class MlxWhisperTranscriber:
    """MLX Whisper backend for Apple Silicon."""

    def __init__(self) -> None:
        import mlx_whisper

        self._mlx = mlx_whisper
        self._repo = "mlx-community/whisper-large-v3-turbo"

    def transcribe(self, audio: Path) -> list[WordTiming]:
        try:
            result = self._mlx.transcribe(
                str(audio),
                path_or_hf_repo=self._repo,
                word_timestamps=True,
                language=None,
            )
        except (OSError, RuntimeError, ValueError, KeyError):
            self._repo = "mlx-community/whisper-base-mlx"
            result = self._mlx.transcribe(
                str(audio),
                path_or_hf_repo=self._repo,
                word_timestamps=True,
                language=None,
            )

        words: list[WordTiming] = []
        segments = result.get("segments") or []
        for segment in segments:
            for w in segment.get("words") or []:
                text = str(w.get("word", "")).strip()
                if not text:
                    continue
                words.append(
                    WordTiming(
                        word=text,
                        start=float(w.get("start", 0.0)),
                        end=float(w.get("end", 0.0)),
                    )
                )
        return words


def select_transcriber() -> Transcriber:
    if (
        sys.platform == "darwin"
        and platform_machine_arm64()
        and importlib.util.find_spec("mlx_whisper") is not None
    ):
        return MlxWhisperTranscriber()
    return FasterWhisperTranscriber()


def platform_machine_arm64() -> bool:
    import platform

    return platform.machine() == "arm64"


@runtime_checkable
class FaceChinDetector(Protocol):
    def detect_chin_y_samples(self, video_path: Path) -> list[float]: ...


def _chin_metrics(samples: list[float]) -> FaceMetrics:
    if not samples:
        return FaceMetrics(
            chin_y_p95=None,
            safe_y_min=250.0,
            frame_width=1080,
            frame_height=1920,
        )
    chin_y_p95 = round(float(np.percentile(samples, 95)))
    safe_y_min = max(250, min(1480, chin_y_p95 + 40))
    return FaceMetrics(
        chin_y_p95=chin_y_p95,
        safe_y_min=float(safe_y_min),
        frame_width=1080,
        frame_height=1920,
    )


def _ensure_face_landmarker_model() -> Path:
    path = FACE_LANDMARKER_PATH
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        with (
            urllib.request.urlopen(
                FACE_LANDMARKER_URL, timeout=FACE_LANDMARKER_DOWNLOAD_TIMEOUT_SEC
            ) as response,
            tmp.open("wb") as handle,
        ):
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
        os.replace(tmp, path)
    except (OSError, urllib.error.URLError):
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    return path


class MediaPipeChinDetector:
    """Sample chin landmark y positions in 1080×1920 overlay space."""

    def detect_chin_y_samples(self, video_path: Path) -> list[float]:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        model_path = _ensure_face_landmarker_model()
        base_options = mp_python.BaseOptions(model_asset_path=str(model_path))
        options = vision.FaceLandmarkerOptions(
            base_options=base_options,
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
        )
        samples: list[float] = []
        with vision.FaceLandmarker.create_from_options(options) as landmarker:
            cap = cv2.VideoCapture(str(video_path))
            if not cap.isOpened():
                return samples
            try:
                fps = cap.get(cv2.CAP_PROP_FPS)
                if fps is None or fps <= 0:
                    fps = 30.0
                frame_interval = max(1, round(fps * 0.5))
                frame_idx = 0
                sampled = 0
                timestamp_ms = 0
                frame_delta_ms = max(1, int(1000.0 / fps))
                while sampled < 240:
                    ok, frame_bgr = cap.read()
                    if not ok:
                        break
                    if frame_idx % frame_interval == 0:
                        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                        result = landmarker.detect_for_video(mp_image, timestamp_ms)
                        timestamp_ms += frame_delta_ms
                        if result.face_landmarks:
                            chin = result.face_landmarks[0][152]
                            y_px = int(chin.y * 1920)
                            samples.append(float(y_px))
                        sampled += 1
                    frame_idx += 1
            finally:
                cap.release()
        return samples


def _video_files_in_raw(raw_dir: Path) -> list[Path]:
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"raw_dir not found: {raw_dir}")
    candidates = [
        child
        for child in raw_dir.iterdir()
        if child.is_file() and child.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not candidates:
        raise FileNotFoundError(f"no video files in {raw_dir}")
    return candidates


def _select_primary_clip(raw_dir: Path) -> Path:
    candidates = _video_files_in_raw(raw_dir)
    return min(candidates, key=lambda p: (-probe_media(p).duration, p.name))


def _input_fingerprint(raw_dir: Path, primary: Path) -> str:
    hasher = hashlib.sha256()
    for path in sorted(_video_files_in_raw(raw_dir), key=lambda p: p.name):
        with path.open("rb") as handle:
            hasher.update(hashlib.file_digest(handle, "sha256").digest())
    hasher.update(b"rf07-v1")
    hasher.update(str(primary).encode())
    return hasher.hexdigest()


def _secondary_clips_for_raw(raw_dir: Path, primary: Path) -> list[SourceClipInfo]:
    secondaries: list[SourceClipInfo] = []
    for path in sorted(_video_files_in_raw(raw_dir), key=lambda p: p.name):
        if path.resolve() == primary.resolve():
            continue
        info = probe_media(path)
        secondaries.append(
            SourceClipInfo(
                source_path=str(path),
                duration=info.duration,
                width=info.width,
                height=info.height,
                fps=info.fps,
                color_transfer=info.color_transfer,
                is_hdr=info.is_hdr,
            )
        )
    return secondaries


def _resolve_output_dir(work_dir: Path, reel_id: str) -> Path:
    if not reel_id or not reel_id.strip():
        raise ValueError("reel_id must not be empty")
    if "/" in reel_id or "\\" in reel_id or ".." in Path(reel_id).parts:
        raise ValueError(f"invalid reel_id: {reel_id!r}")
    out_dir = (Path(work_dir) / reel_id).resolve()
    work_resolved = Path(work_dir).resolve()
    if out_dir == work_resolved or not out_dir.is_relative_to(work_resolved):
        raise ValueError(f"invalid reel_id: {reel_id!r}")
    return out_dir


def _load_cached_analysis(path: Path) -> AnalysisResult | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return AnalysisResult.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError, ValueError):
        return None


def analyze_reel(
    raw_dir: Path,
    reel_id: str,
    work_dir: Path = Path("work"),
    force: bool = False,
    *,
    transcriber: Transcriber | None = None,
    chin_detector: FaceChinDetector | None = None,
) -> AnalysisResult:
    """Analyze primary raw clip and write work/<reel_id>/analysis.json."""
    raw = Path(raw_dir)
    out_dir = _resolve_output_dir(Path(work_dir), reel_id)
    primary = _select_primary_clip(raw)
    fingerprint = _input_fingerprint(raw, primary)
    secondary_clips = _secondary_clips_for_raw(raw, primary)
    analysis_path = out_dir / "analysis.json"

    if not force:
        cached = _load_cached_analysis(analysis_path)
        if cached is not None and cached.input_fingerprint == fingerprint:
            return cached

    cache_wav = out_dir / "_cache" / "primary_16k.wav"
    extract_wav_16k(primary, cache_wav)

    pauses = detect_pauses(cache_wav)
    active_transcriber = transcriber or select_transcriber()
    words = active_transcriber.transcribe(cache_wav)

    detector = chin_detector or MediaPipeChinDetector()
    chin_samples = detector.detect_chin_y_samples(primary)
    face = _chin_metrics(chin_samples)
    clip_info = probe_media(primary)

    result = AnalysisResult(
        schema_version="3.0",
        reel_id=reel_id,
        primary_clip=SourceClipInfo(
            source_path=str(primary),
            duration=clip_info.duration,
            width=clip_info.width,
            height=clip_info.height,
            fps=clip_info.fps,
            color_transfer=clip_info.color_transfer,
            is_hdr=clip_info.is_hdr,
        ),
        secondary_clips=secondary_clips,
        words=words,
        pauses=pauses,
        face=face,
        safe_y_min=face.safe_y_min,
        input_fingerprint=fingerprint,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = analysis_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        result.model_dump_json(indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, analysis_path)
    return result