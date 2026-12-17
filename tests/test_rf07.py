"""RF-07 visual quality, montage primitives, and creator polish tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_render import _ffprobe_wh, _minimal_analysis

from reel_factory import captions, media_prep
from reel_factory.analyze import _input_fingerprint, analyze_reel
from reel_factory.cards import InfoCardLayers, render_info_card_layers
from reel_factory.qa import _caption_timestamp
from reel_factory.render import (
    _collect_timed_overlays,
    build_segment_video_filter,
    build_split_screen_video_filter,
    render_reel,
)
from reel_factory.schema import (
    AnalysisResult,
    ReelManifest,
    SourceClipInfo,
    TimelineSegment,
    WordTiming,
)
from reel_factory.validator import ValidationIssue, validate_manifest


def _run_ffmpeg(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg fixture generation failed")


def _solid_video(path: Path, color: str, *, w: int = 540, h: int = 960, dur: float = 1.2) -> Path:
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={w}x{h}:d={dur}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={dur}",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    return path


def test_standard_safe_fills_portrait_canvas(tmp_path: Path) -> None:
    seg = TimelineSegment(
        type="speaker",
        source_path="p.mp4",
        start=0.0,
        end=1.0,
    )
    vf = build_segment_video_filter(
        seg,
        canvas_w=1080,
        canvas_h=1920,
        framing_mode="standard_safe",
        micro_zoom=False,
        duration_sec=1.0,
    )
    assert "force_original_aspect_ratio=increase,crop=1080:1920" in vf
    assert "decrease" not in vf
    assert "0x141418" not in vf

    src = tmp_path / "portrait_green.mp4"
    frame = tmp_path / "framed.png"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x00FF00:s=1080x1920:d=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ]
    )
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(src),
            "-vf",
            vf,
            "-frames:v",
            "1",
            str(frame),
        ]
    )
    img = Image.open(frame).convert("RGB")
    w, h = img.size
    pad_color = (0x14, 0x14, 0x18)
    left_px = img.getpixel((10, h // 2))
    right_px = img.getpixel((w - 10, h // 2))
    assert left_px != pad_color
    assert right_px != pad_color
    assert left_px[1] > left_px[0]
    assert right_px[1] > right_px[0]


def test_intermediate_crf_12_not_23() -> None:
    venc = media_prep.INTERMEDIATE_X264_VENC
    assert "ultrafast" in venc
    crf_idx = venc.index("-crf")
    assert venc[crf_idx + 1] == "12"
    assert "23" not in venc


def test_render_preview_dimensions(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "rf07-preview",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "H",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
            "cta": {
                "handle": "@aarya.choudhary18",
                "tagline": "Follow",
                "visible_start_sec": 0.75,
            },
        }
    )
    analysis = _minimal_analysis("rf07-preview", str(tree["primary"]))
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    assert outs.preview_mp4 is not None
    assert _ffprobe_wh(outs.preview_mp4) == (720, 1280)


def test_analyze_secondary_clips_sorted(synthetic_av_clip: Path, tmp_path: Path) -> None:
    raw = tmp_path / "Raw"
    raw.mkdir()
    short = raw / "a_short.mp4"
    long = raw / "b_long.mp4"
    for dest, dur in ((short, 1.0), (long, 4.0)):
        _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=duration={dur}:size=320x240:rate=24",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={dur}",
                "-shortest",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(dest),
            ]
        )

    class FakeTranscriber:
        calls = 0

        def transcribe(self, wav: Path) -> list[WordTiming]:
            self.__class__.calls += 1
            return []

    class FakeChin:
        def detect_chin_y_samples(self, video: Path) -> list[float]:
            return [900.0] * 5

    result = analyze_reel(
        raw,
        "montage",
        work_dir=tmp_path / "work",
        force=True,
        transcriber=FakeTranscriber(),
        chin_detector=FakeChin(),
    )
    assert Path(result.primary_clip.source_path).name == "b_long.mp4"
    assert [Path(c.source_path).name for c in result.secondary_clips] == ["a_short.mp4"]


def test_fingerprint_changes_when_sibling_video_added(synthetic_av_clip: Path, tmp_path: Path) -> None:
    raw = tmp_path / "Raw"
    raw.mkdir()
    primary = raw / "main.mp4"
    primary.write_bytes(synthetic_av_clip.read_bytes())
    fp1 = _input_fingerprint(raw, primary)
    (raw / "angle_b.mp4").write_bytes(synthetic_av_clip.read_bytes())
    fp2 = _input_fingerprint(raw, primary)
    assert fp1 != fp2


def test_validator_split_screen_anchor(
    sample_analysis: AnalysisResult,
    broll_index,
) -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "split-anchor",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "split_screen",
                    "source_path": "primary.mp4",
                    "secondary_source_path": "alt.mp4",
                    "start": 0.0,
                    "end": 0.5,
                    "secondary_start": 0.0,
                    "secondary_end": 0.5,
                },
                {
                    "type": "broll",
                    "broll_clip_id": "broll_book",
                    "start": 0.0,
                    "end": 0.5,
                },
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                },
            ],
            "cta": {"handle": "@aarya.choudhary18", "tagline": "Follow"},
        }
    )
    issues = validate_manifest(manifest, sample_analysis, broll_index)
    codes = {i.code for i in issues if i.severity == "error"}
    assert "ERR_CONSECUTIVE_BROLL" not in codes


def test_speaker_secondary_source_trim_bounds(sample_analysis: AnalysisResult) -> None:
    analysis = sample_analysis.model_copy(
        update={
            "secondary_clips": [
                SourceClipInfo(source_path="alt.mp4", duration=2.0, width=640, height=360)
            ]
        }
    )
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "sec-trim",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "alt.mp4",
                    "start": 0.0,
                    "end": 1.0,
                },
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 0.5,
                    "is_final_outro": True,
                },
            ],
            "cta": {"handle": "@aarya.choudhary18", "tagline": "Follow"},
        }
    )
    errors = [i for i in validate_manifest(manifest, analysis, None) if i.severity == "error"]
    assert not any(i.code == "ERR_TRIM_BOUNDS" for i in errors)


def test_words_not_mapped_to_secondary_speaker(sample_analysis: AnalysisResult) -> None:
    analysis = sample_analysis.model_copy(
        update={
            "words": [WordTiming(word="hello", start=0.1, end=0.4)],
            "secondary_clips": [
                SourceClipInfo(source_path="alt.mp4", duration=2.0, width=640, height=360)
            ],
        }
    )
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "map-sec",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "alt.mp4",
                    "start": 0.0,
                    "end": 1.0,
                },
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 0.4,
                    "is_final_outro": True,
                },
            ],
            "cta": {"handle": "@aarya.choudhary18", "tagline": "Follow"},
        }
    )
    mapped = captions.map_words_to_output_timeline(analysis, manifest)
    assert mapped == []


def test_narrative_captions_srt_and_mask(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "narrative",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "narrative_captions": [{"text": "On screen line", "start": 0.2, "end": 0.8}],
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
            "cta": {"handle": "@x", "tagline": "y"},
        }
    )
    analysis = _minimal_analysis("narrative", str(tree["primary"])).model_copy(update={"words": []})
    srt = tree["export_dir"] / "narrative.srt"
    captions.export_srt([], srt, manifest=manifest)
    assert "On screen line" in srt.read_text(encoding="utf-8")
    placements = captions.active_caption_placements_at(
        0.5, manifest, analysis, canvas_w=720, canvas_h=1280
    )
    assert placements
    assert any(np.asarray(p.image.split()[3]).max() > 0 for p in placements)


def test_qa_caption_timestamp_narrative_fallback() -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "cap-ts",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "narrative_captions": [{"text": "Line", "start": 0.4, "end": 0.6}],
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
        }
    )
    analysis = AnalysisResult(
        schema_version="3.0",
        reel_id="cap-ts",
        primary_clip=SourceClipInfo(source_path="p.mp4", duration=1.0),
        words=[],
    )
    assert _caption_timestamp(manifest, analysis) == pytest.approx(0.5)


def test_caption_png_has_stroke_alpha() -> None:
    words = [WordTiming(word="stroke", start=0.0, end=0.5)]
    img = captions._render_phrase_png(words, set(), 400, scale=1.0)
    alpha = np.asarray(img.split()[3])
    assert alpha.max() > 0
    assert (alpha > 0).sum() > img.width * 2


def test_fullscreen_list_suppresses_captions() -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "fs",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 2.0,
                    "is_final_outro": True,
                }
            ],
            "overlays": [
                {
                    "type": "info_card",
                    "style": "fullscreen_list",
                    "start": 0.2,
                    "end": 0.8,
                    "rect": None,
                    "title": "List",
                    "bullets": [{"text": "A", "start": 0.3, "end": 0.7}],
                }
            ],
        }
    )
    windows = captions.flash_suppression_windows(manifest)
    assert (0.2, 0.8) in windows


def test_floating_info_card_does_not_suppress_captions() -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "float",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 2.0,
                    "is_final_outro": True,
                }
            ],
            "overlays": [
                {
                    "type": "info_card",
                    "style": "floating",
                    "start": 0.2,
                    "end": 0.8,
                    "title": "List",
                    "bullets": [{"text": "A", "start": 0.3, "end": 0.7}],
                }
            ],
        }
    )
    windows = captions.flash_suppression_windows(manifest)
    assert not windows


def test_cumulative_info_card_bullets(tmp_path: Path) -> None:
    layers = render_info_card_layers(
        "Title",
        ["one", "two"],
        (640, 380),
        cumulative=True,
    )
    assert isinstance(layers, InfoCardLayers)
    assert len(layers.bullets) == 2

    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "cumul",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 3.0,
                    "is_final_outro": True,
                }
            ],
            "overlays": [
                {
                    "type": "info_card",
                    "style": "floating",
                    "start": 0.0,
                    "end": 3.0,
                    "title": "Tips",
                    "cumulative_bullets": True,
                    "bullets": [
                        {"text": "one", "start": 0.5, "end": 1.0},
                        {"text": "two", "start": 1.5, "end": 2.0},
                    ],
                }
            ],
            "cta": {
                "handle": "@aarya.choudhary18",
                "tagline": "Follow",
                "visible_start_sec": 2.5,
            },
        }
    )
    scratch = tmp_path / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    timed = _collect_timed_overlays(
        manifest, scratch, canvas_w=1080, canvas_h=1920
    )
    bullets = sorted(
        (o for o in timed if o.path.name.endswith("_bullet_0.png") or o.path.name.endswith("_bullet_1.png")),
        key=lambda o: o.path.name,
    )
    assert len(bullets) == 2
    assert bullets[0].end == 3.0
    assert bullets[0].start == 0.5
    mid_t = 1.6
    assert bullets[0].start <= mid_t < bullets[0].end


def test_fullscreen_list_title_layer_qa_png() -> None:
    layers = render_info_card_layers(
        "Title",
        ["bullet"],
        (1080, 1920),
        style="fullscreen_list",
    )
    assert layers.title_layer is not None
    assert layers.background.size == (1080, 1920)


def test_split_screen_render_pixels(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    top = _solid_video(media / "top.mp4", "red", w=540, h=960)
    bottom = _solid_video(media / "bottom.mp4", "blue", w=540, h=960)
    work = tmp_path / "work"
    export = tmp_path / "export"
    sfx = tmp_path / "sfx"
    sfx.mkdir()
    _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.5",
            str(sfx / "whoosh.wav"),
        ]
    )
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "splitpx",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "segments": [
                {
                    "type": "split_screen",
                    "source_path": "bottom.mp4",
                    "secondary_source_path": "top.mp4",
                    "start": 0.0,
                    "end": 0.5,
                    "secondary_start": 0.0,
                    "secondary_end": 0.5,
                    "split_ratio": 0.5,
                },
                {
                    "type": "speaker",
                    "source_path": "bottom.mp4",
                    "start": 0.0,
                    "end": 0.2,
                    "is_final_outro": True,
                },
            ],
            "cta": {
                "handle": "@aarya.choudhary18",
                "tagline": "Follow",
                "visible_start_sec": 0.52,
            },
        }
    )
    analysis = AnalysisResult(
        schema_version="3.0",
        reel_id="splitpx",
        primary_clip=SourceClipInfo(source_path=str(bottom), duration=1.2, width=540, height=960),
        secondary_clips=[
            SourceClipInfo(source_path=str(top), duration=1.2, width=540, height=960)
        ],
        words=[],
    )
    outs = render_reel(
        manifest,
        analysis,
        work_dir=work,
        export_dir=export,
        mode="preview",
        sfx_dir=sfx,
        media_root=media,
        skip_qa=True,
    )
    assert outs.preview_mp4 is not None
    frame = tmp_path / "frame.png"
    _run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(outs.preview_mp4),
            "-frames:v",
            "1",
            str(frame),
        ]
    )
    img = np.asarray(Image.open(frame).convert("RGB"))
    h = img.shape[0]
    top_px = img[h // 4]
    bot_px = img[(3 * h) // 4]
    assert top_px[:, 0].mean() > top_px[:, 2].mean()
    assert bot_px[:, 2].mean() > bot_px[:, 0].mean()
    graph = build_split_screen_video_filter(
        canvas_w=720, canvas_h=1280, split_ratio=0.5, framing_mode="full_bleed_chin_safe"
    )
    assert "vstack" in graph


def test_fullscreen_list_qa_passes(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "fsqa",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "narrative_captions": [{"text": "Say this", "start": 0.2, "end": 0.7}],
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "primary.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
            "overlays": [
                {
                    "type": "info_card",
                    "style": "fullscreen_list",
                    "start": 0.35,
                    "end": 0.55,
                    "rect": None,
                    "title": "Tips",
                    "bullets": [{"text": "First", "start": 0.36, "end": 0.5}],
                }
            ],
            "cta": {
                "handle": "@aarya.choudhary18",
                "tagline": "Follow",
                "visible_start_sec": 0.75,
            },
        }
    )
    analysis = _minimal_analysis("fsqa", str(tree["primary"])).model_copy(update={"words": []})
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    assert outs.preview_mp4 is not None
    assert outs.qa_passed is True
    assert outs.qa_violations == []


def test_narrative_overlap_emits_error() -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "nov",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "narrative_captions": [
                {"text": "a", "start": 0.0, "end": 0.5},
                {"text": "b", "start": 0.4, "end": 0.9},
            ],
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
            "cta": {"handle": "@a", "tagline": "b"},
        }
    )
    analysis = AnalysisResult(
        schema_version="3.0",
        reel_id="nov",
        primary_clip=SourceClipInfo(source_path="p.mp4", duration=1.0),
    )
    issues = validate_manifest(manifest, analysis, None)
    assert any(i.code == "ERR_NARRATIVE_OVERLAP" for i in issues)


def test_warn_caption_word_count() -> None:
    manifest = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "wc",
            "framing_mode": "full_bleed_chin_safe",
            "top_header_text": "T",
            "hook_badge_text": "Hook",
            "narrative_captions": [
                {
                    "text": "one two three four five six seven eight nine",
                    "start": 0.0,
                    "end": 0.5,
                }
            ],
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "p.mp4",
                    "start": 0.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
            "cta": {"handle": "@a", "tagline": "b"},
        }
    )
    analysis = AnalysisResult(
        schema_version="3.0",
        reel_id="wc",
        primary_clip=SourceClipInfo(source_path="p.mp4", duration=1.0),
    )
    issues = validate_manifest(manifest, analysis, None)
    assert any(i.code == "WARN_CAPTION_WORD_COUNT" for i in issues if isinstance(i, ValidationIssue))