"""B-roll contact sheet preparation and index upsert helpers."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from reel_factory.media_prep import MediaPrepError, probe_media
from reel_factory.schema import BrollClipMeta, BrollIndex

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
FRAME_EXTRACT_TIMEOUT_SEC = 30
TILE_SIZE = (320, 540)
SHEET_SIZE = (960, 540)


def _load_broll_index(index_path: Path) -> BrollIndex:
    if not index_path.is_file():
        return BrollIndex(schema_version="3.0", clips={})
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    return BrollIndex.model_validate(payload)


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _probe_duration(path: Path) -> float:
    return probe_media(path).duration


def _extract_frame_ffmpeg(video: Path, timestamp_sec: float) -> Image.Image:
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-ss",
        str(timestamp_sec),
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "-",
    ]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=FRAME_EXTRACT_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("frame extract failed") from exc
    if proc.returncode != 0 or not proc.stdout:
        stderr = (proc.stderr or b"")[-400:]
        raise RuntimeError(f"frame extract failed: {stderr!r}")
    return Image.open(BytesIO(proc.stdout))


def _fit_tile(img: Image.Image, size: tuple[int, int] = TILE_SIZE) -> Image.Image:
    canvas = Image.new("RGB", size, (24, 24, 24))
    contained = ImageOps.contain(img.convert("RGB"), size, method=Image.Resampling.LANCZOS)
    offset = ((size[0] - contained.width) // 2, (size[1] - contained.height) // 2)
    canvas.paste(contained, offset)
    return canvas


def _format_timestamp(sec: float) -> str:
    minutes = int(sec // 60)
    seconds = sec - minutes * 60
    return f"{minutes:02d}:{seconds:04.1f}"


def _render_contact_sheet(
    clip_name: str,
    frames: list[tuple[float, Image.Image]],
) -> Image.Image:
    sheet = Image.new("RGB", SHEET_SIZE, (16, 16, 16))
    draw = ImageDraw.Draw(sheet)
    for col, (timestamp, frame_img) in enumerate(frames[:3]):
        tile = _fit_tile(frame_img)
        x = col * TILE_SIZE[0]
        sheet.paste(tile, (x, 0))
        label = f"{clip_name}\nt={_format_timestamp(timestamp)}"
        draw.text((x + 8, 8), label, fill=(240, 240, 240))
    return sheet


def _indexed_sha256_set(index: BrollIndex) -> set[str]:
    known: set[str] = set()
    for meta in index.clips.values():
        if meta.sha256:
            known.add(meta.sha256)
    return known


def prepare_broll_sheets(
    broll_dir: Path = Path("Broll"),
    index_path: Path = Path("Broll/index.json"),
    sheets_dir: Path = Path("work/_broll_sheets"),
) -> list[Path]:
    """Generate JPEG contact sheets for b-roll clips not yet indexed."""
    root = Path(broll_dir)
    if not root.is_dir():
        return []

    index = _load_broll_index(Path(index_path))
    known_sha = _indexed_sha256_set(index)
    known_ids = set(index.clips.keys())
    sheets_root = Path(sheets_dir)
    sheets_root.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    videos: list[Path] = []
    for child in sorted(root.iterdir()):
        if child.is_file() and child.suffix.lower() in VIDEO_EXTENSIONS:
            videos.append(child)

    for video in videos:
        try:
            digest = _file_sha256(video)
        except OSError:
            continue
        clip_id = digest[:12]
        if digest in known_sha or clip_id in known_ids:
            continue

        try:
            duration = _probe_duration(video)
        except (OSError, MediaPrepError, ValueError):
            continue

        if duration <= 0:
            continue

        timestamps = [0.2 * duration, 0.5 * duration, 0.8 * duration]
        frame_images: list[tuple[float, Image.Image]] = []
        for ts in timestamps:
            try:
                frame_images.append((ts, _extract_frame_ffmpeg(video, ts)))
            except RuntimeError:
                frame_images = []
                break

        if len(frame_images) < 3:
            continue

        sheet = _render_contact_sheet(video.name, frame_images)
        out_path = sheets_root / f"{clip_id}.jpg"
        sheet.save(out_path, format="JPEG", quality=90)
        print(out_path)
        created.append(out_path)

    return created


def upsert_broll_entry(index_path: Path, entry: BrollClipMeta) -> BrollIndex:
    """Merge one clip into the b-roll index with atomic write."""
    if not entry.clip_id:
        raise ValueError("BrollClipMeta.clip_id is required for upsert")
    index = _load_broll_index(index_path)
    clips = dict(index.clips)
    clips[entry.clip_id] = entry
    updated = BrollIndex(schema_version="3.0", clips=clips)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".json.tmp")
    tmp.write_text(updated.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, index_path)
    return updated