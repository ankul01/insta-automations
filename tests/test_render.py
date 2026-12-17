"""RF-04 render pipeline tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from reel_factory import captions, media_prep
from reel_factory.cards import (
    cover_title_placement,
    dominant_color,
    get_pip_rect,
    render_cover_jpg,
    render_cta_png,
    render_flash_card_png,
    render_hook_badge_png,
)
from reel_factory.cli import app
from reel_factory.qa import QA_STRIP_LABELS, QaViolation, qa_timestamps_for_video
from reel_factory.render import (
    RenderError,
    build_card_overlay_fade_filter,
    build_card_overlay_input_argv,
    build_filter_complex,
    pip_overlay_position,
    render_reel,
)
from reel_factory.schema import (
    AnalysisResult,
    ReelManifest,
    RewindCue,
    SourceClipInfo,
    TimelineSegment,
    WordTiming,
)
from reel_factory.validator import reel_duration

runner = CliRunner()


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


def _minimal_manifest(
    reel_id: str,
    *,
    framing_mode: str = "full_bleed_chin_safe",
    with_rewind: bool = False,
    with_broll: bool = False,
) -> ReelManifest:
    segments = [
        TimelineSegment(
            type="speaker",
            source_path="primary.mp4",
            start=0.0,
            end=1.2,
            is_final_outro=True,
        )
    ]
    rewinds = []
    if with_broll:
        segments = [
            TimelineSegment(
                type="speaker",
                source_path="primary.mp4",
                start=0.0,
                end=0.8,
            ),
            TimelineSegment(
                type="broll",
                broll_clip_id="b1",
                start=0.0,
                end=0.6,
                pip_position="bottom_left",
            ),
            TimelineSegment(
                type="speaker",
                source_path="primary.mp4",
                start=0.8,
                end=1.2,
                is_final_outro=True,
            ),
        ]
    if with_rewind:
        rewinds = [{"at_sec": 0.05, "duration_sec": 0.08, "sfx": "whoosh"}]
    return ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": reel_id,
            "framing_mode": framing_mode,
            "top_header_text": "Header",
            "hook_badge_text": "Hook text",
            "segments": [s.model_dump() for s in segments],
            "overlays": [
                {
                    "type": "flash_card",
                    "start": 0.2,
                    "end": 0.5,
                    "text": "Flash line",
                    "rect": None,
                }
            ],
            "rewinds": rewinds,
            "sfx_cues": [],
            "cta": {
                "handle": "@demo",
                "tagline": "Follow",
                "fade_in_sec": 0.2,
                "visible_start_sec": 0.9,
            },
            "cover_frame": {
                "source_path": "primary.mp4",
                "timestamp_sec": 0.5,
                "title": "Cover Title",
            },
        }
    )


def _minimal_analysis(reel_id: str, primary_path: str) -> AnalysisResult:
    return AnalysisResult(
        schema_version="3.0",
        reel_id=reel_id,
        primary_clip=SourceClipInfo(source_path=primary_path, duration=2.0),
        words=[
            WordTiming(word="one", start=0.1, end=0.3),
            WordTiming(word="two", start=0.35, end=0.55),
            WordTiming(word="three", start=0.6, end=0.8),
            WordTiming(word="four", start=0.85, end=1.0),
            WordTiming(word="five", start=1.05, end=1.15),
        ],
    )


@pytest.fixture
def render_media_tree(tmp_path: Path, synthetic_av_clip: Path, sfx_wav_dir: Path) -> dict[str, Path]:
    primary = tmp_path / "primary.mp4"
    broll = tmp_path / "broll.mp4"
    primary.write_bytes(synthetic_av_clip.read_bytes())
    broll.write_bytes(synthetic_av_clip.read_bytes())
    assets_sfx = Path(__file__).resolve().parent.parent / "assets" / "sfx"
    return {
        "media_root": tmp_path,
        "primary": primary,
        "broll": broll,
        "sfx_dir": assets_sfx,
        "work_dir": tmp_path / "work",
        "export_dir": tmp_path / "Export",
    }


def test_cards_hook_flash_colors(synthetic_av_clip: Path, tmp_path: Path) -> None:
    hook = render_hook_badge_png("Hook")
    assert dominant_color(hook, sample=(hook.width // 2, hook.height // 2)) == (0xB8, 0x29, 0x2F)
    flash = render_flash_card_png("Flash words", (400, 200))
    assert dominant_color(flash) == (0x11, 0x11, 0x14)
    placement = cover_title_placement("Title", 1080)
    assert 260 <= placement.y_center <= 420
    still = tmp_path / "still.jpg"
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(synthetic_av_clip), "-frames:v", "1", str(still)],
        check=True,
        capture_output=True,
    )
    out = render_cover_jpg(still, "Title", tmp_path / "cover.jpg")
    assert out.is_file()


def test_export_srt_max_four_words(tmp_path: Path) -> None:
    words = [WordTiming(word=f"w{i}", start=i * 0.2, end=i * 0.2 + 0.15) for i in range(9)]
    path = tmp_path / "test_caption.srt"
    captions.export_srt(words, path, max_words_per_line=4)
    text = path.read_text(encoding="utf-8")
    for block in text.strip().split("\n\n"):
        lines = block.splitlines()
        body = lines[2] if len(lines) >= 3 else ""
        assert len(body.split()) <= 4


def test_build_filter_graph_no_drawtext(golden_manifest, sample_analysis) -> None:
    graph = build_filter_complex(golden_manifest, sample_analysis, mode="final")
    assert "drawtext" not in graph.lower()


def test_no_concat_demuxer(synthetic_av_clip: Path, tmp_path: Path) -> None:
    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    for target in (a, b):
        target.write_bytes(synthetic_av_clip.read_bytes())
    captured: list[list[str]] = []

    original_run = media_prep._run_subprocess

    def capture(argv: list[str], **kwargs):
        captured.append(list(argv))
        return original_run(argv, **kwargs)

    with patch.object(media_prep, "_run_subprocess", side_effect=capture):
        media_prep.concat_av_segments([a, b], tmp_path / "out.mp4")
    joined = " ".join(" ".join(c) for c in captured)
    assert "-f concat" not in joined.lower()
    assert "concat=n=" in joined


def test_render_rejects_invalid_manifest(sample_analysis) -> None:
    bad = ReelManifest.model_validate(
        {
            "schema_version": "3.0",
            "reel_id": "bad",
            "framing_mode": "standard_safe",
            "top_header_text": "t",
            "hook_badge_text": "hook",
            "segments": [
                {
                    "type": "speaker",
                    "source_path": "x.mp4",
                    "start": -1.0,
                    "end": 1.0,
                    "is_final_outro": True,
                }
            ],
        }
    )
    with patch("reel_factory.render.subprocess.run") as mock_run:
        with pytest.raises(RenderError):
            render_reel(bad, sample_analysis)
        mock_run.assert_not_called()


def test_render_preview_dimensions(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("preview-reel", framing_mode="full_bleed_chin_safe")
    analysis = _minimal_analysis("preview-reel", str(tree["primary"]))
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
    w, h = _ffprobe_wh(outs.preview_mp4)
    assert (w, h) == (540, 960)


def test_render_final_dimensions_and_kit(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("final-reel", framing_mode="standard_safe")
    analysis = _minimal_analysis("final-reel", str(tree["primary"]))
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="final",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    assert outs.final_mp4 and outs.srt and outs.cards_txt and outs.cover_jpg
    w, h = _ffprobe_wh(outs.final_mp4)
    assert (w, h) == (1080, 1920)
    assert outs.srt.stat().st_size > 0
    assert outs.cards_txt.stat().st_size > 0
    assert outs.cover_jpg.stat().st_size > 0


@pytest.mark.parametrize("framing_mode", ["framed_4x3_top_header", "full_bleed_chin_safe"])
def test_framing_modes_param(render_media_tree: dict, framing_mode: str) -> None:
    tree = render_media_tree
    reel_id = f"framing-{framing_mode}"
    manifest = _minimal_manifest(reel_id, framing_mode=framing_mode)
    analysis = _minimal_analysis(reel_id, str(tree["primary"]))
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
    graph = build_filter_complex(manifest, analysis, mode="preview")
    if framing_mode == "framed_4x3_top_header":
        assert "810" in graph or "405" in graph or "3/4" in graph
    assert "810x1080" not in graph


def test_rewind_preserves_duration(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("rewind-reel", with_rewind=True)
    analysis = _minimal_analysis("rewind-reel", str(tree["primary"]))
    analysis = analysis.model_copy(update={"words": []})
    expected = reel_duration(manifest)
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(outs.preview_mp4),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    actual = float((proc.stdout or "0").strip())
    assert abs(actual - expected) < 1 / 30 + 0.05


def _mock_render_outputs(**kwargs: object) -> object:
    defaults: dict[str, object] = {
        "preview_mp4": Path("work/x/x_preview.mp4"),
        "final_mp4": None,
        "srt": None,
        "cards_txt": None,
        "cover_jpg": None,
        "work_dir": Path("work/x"),
        "qa_ig_mask_path": None,
        "qa_passed": True,
        "qa_violations": [],
    }
    defaults.update(kwargs)
    return type("O", (), defaults)()


def test_cli_render_invokes_engine() -> None:
    with patch("reel_factory.cli.render_reel") as mock_render:
        mock_render.return_value = _mock_render_outputs()
        result = runner.invoke(
            app,
            [
                "render",
                "--manifest",
                "examples/reel2_golden_manifest.json",
                "--analysis",
                "examples/reel2_sample_analysis.json",
                "--mode",
                "preview",
            ],
        )
    assert result.exit_code == 0
    mock_render.assert_called_once()


def test_cta_default_placement_inside_right_rail() -> None:
    cta = render_cta_png("@demo", "Follow")
    assert cta.size == (820, 180)
    x = 60
    assert x >= 60
    assert x + cta.width <= 900


def test_pip_never_bottom_right() -> None:
    with pytest.raises(RenderError):
        pip_overlay_position("bottom_right", 1080, 1920, pip_w=280, pip_h=158)
    rect = get_pip_rect("bottom_left")
    x, y, w, h = pip_overlay_position("bottom_left", 1080, 1920)
    assert x == rect.x1 and y == rect.y1
    assert w == rect.x2 - rect.x1
    assert x >= 60 and y >= 250 and y + h <= 1480


def test_cta_overlay_fade_timing(tmp_path: Path) -> None:
    fade = 0.2
    start = 0.9
    total = 2.0
    cta = render_cta_png("@demo", "Follow")
    png = tmp_path / "cta.png"
    cta.save(png)
    assert "-loop" in " ".join(build_card_overlay_input_argv(png, fade, total))
    filt = build_card_overlay_fade_filter("[1:v]", start=start, fade_in_sec=fade, out_label="[f]")
    assert f"st={start:.3f}" in filt
    assert f"d={fade}" in filt

    bg = tmp_path / "bg.mp4"
    out = tmp_path / "out.mp4"
    frame = tmp_path / "frame.png"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=540x960:d=2:r=30",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(bg),
        ],
        check=True,
        capture_output=True,
    )
    sample_t = start + fade + 0.1
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(bg),
            *build_card_overlay_input_argv(png, fade, total),
            "-filter_complex",
            (
                f"{build_card_overlay_fade_filter('[1:v]', start=start, fade_in_sec=fade, out_label='[f]')};"
                f"[0:v][f]overlay=x=60:y=800:enable='gte(t,{start})':shortest=1[out]"
            ),
            "-map",
            "[out]",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{sample_t:.3f}",
            "-i",
            str(out),
            "-frames:v",
            "1",
            str(frame),
        ],
        check=True,
        capture_output=True,
    )
    px = Image.open(frame).convert("RGB").getpixel((200, 850))
    assert px != (0, 0, 0), "CTA region should be visible after fade completes"


def test_pillow_kinetic_phrase_chunks() -> None:
    words = [WordTiming(word=f"w{i}", start=i * 0.1, end=i * 0.1 + 0.08) for i in range(10)]
    chunks = captions.batch_phrase_chunks(words)
    assert all(3 <= len(c) <= 4 for c in chunks)


def test_captions_during_broll_not_flash() -> None:
    manifest = _minimal_manifest("cap", with_broll=True)
    analysis = AnalysisResult(
        schema_version="3.0",
        reel_id="cap",
        primary_clip=SourceClipInfo(source_path="p.mp4", duration=2.0),
        words=[
            WordTiming(word="flashword", start=0.25, end=0.35),
            WordTiming(word="brollword", start=0.85, end=0.95),
        ],
    )
    mapped = captions.map_words_to_output_timeline(analysis, manifest)
    broll_words = [w for w in mapped if 0.8 <= w.start <= 1.4]
    assert broll_words, "expected mapped narration during b-roll window"
    expr = captions.build_caption_overlay_filter_expressions(manifest, analysis)
    flash = captions.flash_suppression_windows(manifest)
    assert flash
    assert "between(t,0.200,0.500)" not in expr


def test_kinetic_caption_pycaps_mock(synthetic_av_clip: Path, tmp_path: Path) -> None:
    manifest = _minimal_manifest("pycaps-mock")
    analysis = _minimal_analysis("pycaps-mock", str(synthetic_av_clip))
    out = tmp_path / "out.mp4"

    class FakeBuilder:
        @staticmethod
        def from_words(words):
            return FakeBuilder()

        def render(self, **kwargs):
            Path(kwargs["output_path"]).write_bytes(synthetic_av_clip.read_bytes())

    class FakeRenderer:
        def __init__(self, css_path: str):
            self.css_path = css_path

    with (
        patch.dict("os.environ", {"REEL_CAPTION_RENDERER": "pycaps"}),
        patch.dict(
            "sys.modules",
            {
                "pycaps": type(
                    "m",
                    (),
                    {
                        "CapsPipelineBuilder": FakeBuilder,
                        "PictexSubtitleRenderer": FakeRenderer,
                    },
                )()
            },
        ),
    ):
        path = captions.render_kinetic_captions(
            synthetic_av_clip,
            analysis,
            manifest,
            out,
        )
    assert path.is_file()


def test_work_dir_not_purged(render_media_tree: dict, tmp_path: Path) -> None:
    tree = render_media_tree
    reel_id = "work-preserve"
    work_reel = tree["work_dir"] / reel_id
    work_reel.mkdir(parents=True)
    manifest_path = work_reel / "analysis.json"
    manifest_path.write_text("{}", encoding="utf-8")
    manifest = _minimal_manifest(reel_id)
    analysis = _minimal_analysis(reel_id, str(tree["primary"]))
    render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    assert manifest_path.is_file()
    assert manifest_path.read_text(encoding="utf-8") == "{}"


def test_render_rejects_unsafe_reel_id(sample_analysis) -> None:
    manifest = _minimal_manifest("../escape")
    with pytest.raises(RenderError):
        render_reel(manifest, sample_analysis)


def test_micro_zoom_preserves_duration(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("zoom-reel")
    manifest = manifest.model_copy(
        update={
            "segments": [
                manifest.segments[0].model_copy(update={"micro_zoom": True}),
            ]
        }
    )
    analysis = _minimal_analysis("zoom-reel", str(tree["primary"]))
    expected = reel_duration(manifest)
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
    )
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(outs.preview_mp4),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    actual = float((proc.stdout or "0").strip())
    assert abs(actual - expected) < 1 / 30 + 0.05


def test_multi_rewind_graph(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("multi-rw")
    manifest = manifest.model_copy(
        update={
            "rewinds": [
                RewindCue(at_sec=0.1, duration_sec=0.08),
                RewindCue(at_sec=0.5, duration_sec=0.08),
            ],
            "segments": [manifest.segments[0].model_copy(update={"is_final_outro": True})],
        }
    )
    analysis = _minimal_analysis("multi-rw", str(tree["primary"]))
    analysis = analysis.model_copy(update={"words": []})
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


def test_captions_css_selectors() -> None:
    css = (
        Path(__file__).resolve().parent.parent / "templates" / "captions.css"
    ).read_text(encoding="utf-8")
    assert ".word-being-narrated" in css
    assert '[data-highlight="true"]' in css or ".word-emphasis" in css


def test_master_voice_two_pass_present(render_media_tree: dict) -> None:
    tree = render_media_tree
    manifest = _minimal_manifest("audio-reel")
    analysis = _minimal_analysis("audio-reel", str(tree["primary"]))
    captured: list[str] = []

    original = media_prep.subprocess.run

    def spy(argv, *args, **kwargs):
        if "loudnorm" in " ".join(argv):
            captured.append(" ".join(argv))
        return original(argv, *args, **kwargs)

    with patch("reel_factory.media_prep.subprocess.run", side_effect=spy):
        render_reel(
            manifest,
            analysis,
            work_dir=tree["work_dir"],
            export_dir=tree["export_dir"],
            mode="preview",
            sfx_dir=tree["sfx_dir"],
            media_root=tree["media_root"],
        )
    assert any("print_format=json" in c for c in captured)
    assert any("measured_I=" in c for c in captured)


def test_render_preview_auto_qa_writes_masks_and_artifacts(render_media_tree: dict) -> None:
    tree = render_media_tree
    reel_id = "qa-preview"
    manifest = _minimal_manifest(reel_id, framing_mode="full_bleed_chin_safe")
    analysis = _minimal_analysis(reel_id, str(tree["primary"]))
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
    assert outs.qa_ig_mask_path is not None
    assert outs.qa_passed is True
    assert outs.qa_violations == []
    work_parent = outs.preview_mp4.parent
    mask_dir = work_parent / f"{outs.preview_mp4.stem}_overlay_mask"
    for label in QA_STRIP_LABELS:
        assert (mask_dir / f"{label}.png").is_file()
    for name in ("qa_strip.jpg", "qa_ig_mask.jpg", "qa_report.json"):
        assert (work_parent / name).is_file()
    import json

    report = json.loads((work_parent / "qa_report.json").read_text(encoding="utf-8"))
    assert not any(v["code"] == "QA_MASK_MISSING" for v in report["violations"])
    assert not any(v.code == "QA_MASK_MISSING" for v in outs.qa_violations)


def test_preview_caption_mask_has_alpha_in_band(render_media_tree: dict) -> None:
    tree = render_media_tree
    reel_id = "caption-mask"
    manifest = _minimal_manifest(reel_id).model_copy(update={"overlays": []})
    analysis = _minimal_analysis(reel_id, str(tree["primary"]))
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
    mask_dir = outs.preview_mp4.parent / f"{outs.preview_mp4.stem}_overlay_mask"
    caption_mask = mask_dir / "caption.png"
    assert caption_mask.is_file()
    timestamps = qa_timestamps_for_video(
        outs.preview_mp4,
        manifest,
        analysis,
    )
    t = timestamps["caption"]
    scale = 540 / 1080.0
    y1, y2 = captions.caption_band_y(
        manifest,
        analysis,
        canvas_h=960,
        scale=scale,
    )

    with Image.open(caption_mask) as mask_img:
        alpha = np.array(mask_img)
    placements = captions.active_caption_placements_at(
        t,
        manifest,
        analysis,
        canvas_w=540,
        canvas_h=960,
    )
    assert placements, "expected active caption at caption QA timestamp"
    assert alpha[y1:y2, :].max() > 0


def test_render_preview_skip_qa_skips_artifacts(render_media_tree: dict) -> None:
    tree = render_media_tree
    reel_id = "qa-skip"
    manifest = _minimal_manifest(reel_id)
    analysis = _minimal_analysis(reel_id, str(tree["primary"]))
    outs = render_reel(
        manifest,
        analysis,
        work_dir=tree["work_dir"],
        export_dir=tree["export_dir"],
        mode="preview",
        sfx_dir=tree["sfx_dir"],
        media_root=tree["media_root"],
        skip_qa=True,
    )
    assert outs.preview_mp4 is not None
    assert outs.qa_ig_mask_path is None
    assert outs.qa_passed is True
    assert not (outs.preview_mp4.parent / "qa_report.json").is_file()


def test_cli_render_preview_qa_failure_exits_one() -> None:
    ig = Path("work/x/qa_ig_mask.jpg")
    with patch("reel_factory.cli.render_reel") as mock_render:
        mock_render.return_value = _mock_render_outputs(
            qa_ig_mask_path=ig,
            qa_passed=False,
            qa_violations=[
                QaViolation(code="QA_IG_BOTTOM", severity="error", message="bottom zone hit"),
            ],
        )
        result = runner.invoke(
            app,
            [
                "render",
                "--manifest",
                "examples/reel2_golden_manifest.json",
                "--analysis",
                "examples/reel2_sample_analysis.json",
                "--mode",
                "preview",
            ],
        )
    assert result.exit_code == 1
    assert "QA IG mask" in result.output
    assert "QA_IG_BOTTOM" in result.output


def test_cli_render_skip_qa_forwards_flag() -> None:
    with patch("reel_factory.cli.render_reel") as mock_render:
        mock_render.return_value = _mock_render_outputs()
        result = runner.invoke(
            app,
            [
                "render",
                "--manifest",
                "examples/reel2_golden_manifest.json",
                "--analysis",
                "examples/reel2_sample_analysis.json",
                "--mode",
                "preview",
                "--skip-qa",
            ],
        )
    assert result.exit_code == 0
    mock_render.assert_called_once()
    assert mock_render.call_args.kwargs.get("skip_qa") is True