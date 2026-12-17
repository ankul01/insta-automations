---
plan_id: 20261217-052755-rf-07-visual-quality-montage-primitives
status: draft
created_at: 2026-12-17T05:27:55Z
revised_at: 2026-12-17T05:36:56Z
---

> **Human Review Required:** This document is a draft technical plan. Review clarifying questions (reply `/revise` to change defaults), acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-07: Visual Quality, Montage Primitives & Creator Polish Overhaul

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- **Precondition:** RF-01–RF-06 are on `main` / branch base. Existing symbols remain: `validate_manifest`, `output_timeline`, `reel_duration`, `render_reel`, `generate_qa_artifacts`, `AnalysisResult.primary_clip`, `probe_media`, `concat_av_segments`, `master_voice_audio`, CLI entrypoint `reel` → `reel_factory.cli:app`, dev tooling `uv`, `pytest`, `ruff`, Python `3.12`.
- **`schema_version`** stays **`"3.0"`**; all new manifest/analysis fields are **optional with safe defaults** so `examples/reel2_golden_manifest.json`, `examples/reel2_sample_analysis.json`, and `examples/reel2_broll_index.json` validate and render **without edits**.
- **Intermediate H.264:** Introduce a single shared argv fragment (module-level constant on `media_prep.py`, e.g. `INTERMEDIATE_X264_VENC`) `["-c:v","libx264","-preset","ultrafast","-crf","12","-pix_fmt","yuv420p"]` plus existing bt709 / `+write_colr` tags where already applied; imported by `render.py` and `captions.py` to avoid drift. Delivery compression remains **only** in `render._mux_av()`.
- **Analysis cache:** Bump `analyze._input_fingerprint()` salt (e.g. `b"rf07-v1"`) and include deterministic hashes of **all** sibling video files in `--raw <dir>` so adding `secondary_clips` invalidates stale `analysis.json`.
- **Fonts:** Continue `cards.load_font("sans_bold" | "serif_italic")` → `assets/fonts/NotoSans-Bold.ttf` / `NotoSerif-Italic.ttf` (Hatch `force-include` unchanged).
- **QA preview geometry:** `qa.py` keeps `PREVIEW_WIDTH = 540`, `PREVIEW_HEIGHT = 960` for strip/mask cells; preview MP4 becomes **720×1280**, downscaled inside `_sample_frames()` / existing scale helpers—no change to IG dead-zone constants on the 1080×1920 logical canvas.
- **Protected paths:** Do not modify `.github/workflows/**`, `.agent-factory.yml`, or the three `examples/reel2_*` golden fixtures.
- **Deploy:** `deploy_mode: local`—no hosted deploy steps in this PR.
- **Montage `ERR_SPEAKER_ANCHOR` exemption (approved):** Skip `ERR_SPEAKER_ANCHOR` when `len(manifest.narrative_captions) > 0` **or** when speaker share &lt; 55% and `(montage_broll + split_screen)` share ≥ 45% of reel duration; golden `reel2` talking-head manifests remain unchanged.
- **`top_header_text` framing (approved):** Only `framed_4x3_top_header` renders `top_header_text`; `standard_safe` and `full_bleed_chin_safe` are full-bleed with centered hook badge at y≈260.
- **Caption word count (approved):** `NarrativeCaption.text` over 8 words emits **`WARN_CAPTION_WORD_COUNT`** (warning only), not a blocking error.
- **`split_screen` `audio_mode: "auto"` without top-clip audio (approved):** Fall back to trimmed `analysis.primary_clip` voiceover for the segment duration; inject silent audio only if neither clip yields audio.
- **Multi-clip `speaker` segments:** `validator.py` resolves `seg.source_path` against `[analysis.primary_clip, *analysis.secondary_clips]` (matching full path or basename) for **`speaker`** and **`split_screen`** segments so montage trims against shorter secondary angles validate accurately. `captions.py` `map_words_to_output_timeline()` maps `analysis.words` only onto `speaker` segments whose `source_path` is `None` or matches `analysis.primary_clip.source_path`—never overlay primary Whisper words onto a secondary camera angle.
- **Caption suppression scope:** Suppress Whisper captions and `narrative_captions` **only** during `flash_card` and `info_card` where `style == "fullscreen_list"`. **`floating`** `info_card` overlays do **not** suppress captions.
- **`fullscreen_list` RF-05 QA:** `InfoCardLayers` gains optional `title_layer: Image.Image | None`; only the full-canvas dark scrim is marked `is_fullscreen_backdrop=True`, while `title_layer` and bullet cards rasterize into `{label}.png` for safe-zone QA. `fullscreen_list` overlays use **`rect: null`** in manifests; `validator.py` and `qa.py` must not emit false `ERR_SAFE_ZONE` / `QA_IG_*` on those overlays.

## 2. Scope and Non-Goals

- **In Scope:**
  - **R1** Framing: `standard_safe` full-bleed `increase,crop`; `framed_4x3_top_header` fill-crop 4:3 window; hook/header non-overlap and horizontal centering per RF-07.
  - **R2** Encode quality: CRF-12 ultrafast intermediates in `render.py`, `captions.py`, `media_prep.py`; preview **720×1280** CRF-20; final **1080×1920** CRF-17 `+faststart+write_colr`.
  - **R3** `AnalysisResult.secondary_clips`, `TimelineSegment` **`split_screen`** + render stack (`vstack`, divider); multi-clip `speaker` trim validation and primary-only Whisper word mapping.
  - **R4** `NarrativeCaption` / `narrative_captions`, Pillow stroke/shadow typography, shared placement with kinetic captions / SRT / QA masks; caption suppression during **`flash_card`** and **`info_card` with `style: "fullscreen_list"` only (not floating `info_card`).
  - **R5** Card/CTA visual overhaul in `cards.py`, cumulative bullets, `fullscreen_list` info cards with scrim/title-layer split for RF-05 QA backdrop handling.
  - **R6** Creative direction updates in `Style/style-guide.md`, `.agents/skills/make-reel/SKILL.md`, `GEMINI.md` (multi-clip `Raw/<reel-folder>/`, `rect: null` for `fullscreen_list`).
  - **R7** Offline tests across `tests/test_schema.py`, `test_validator.py`, `test_analyze.py`, `test_render.py`, `test_qa.py`, `test_packaging.py`, `tests/test_media_prep.py` (and zero-regression golden validate).

- **Non-Goals:**
  - Apify scraper, background music, `xfade` transitions, Playwright/Chromium, Instagram/YouTube posting, changes to `.github/workflows/**` / `.agent-factory.yml`, edits to golden `examples/reel2_*` JSON, FFmpeg `drawtext`, concat **demuxer**, non-`3.0` schema version bumps.

## 3. Acceptance Criteria

1. **Given** a synthetic **1080×1920** portrait source and `framing_mode: "standard_safe"`, **when** preview/final segment video filters run, **then** `build_segment_video_filter` contains `force_original_aspect_ratio=increase,crop={canvas_w}:{canvas_h}` and **does not** contain `force_original_aspect_ratio=decrease` or `pad=...:color=0x141418` for `standard_safe`; pixel probes at `(10, 500)` and `(width-10, 500)` match source chroma—not padding `#141418`.
2. **Given** `framed_4x3_top_header`, **when** rendering portrait input, **then** the 4:3 window uses `increase,crop` on `box_w×box_h` (not `decrease` letterbox); probe inside the 4:3 window center is non-padding.
3. **Given** any intermediate FFmpeg encode in `_render_segment_mp4`, `_apply_rewinds_inplace`, `_apply_card_overlays`, `render_kinetic_captions`, `normalize_to_proxy`, `prep_speaker_av`, `concat_av_segments`, **when** tests inspect argv, **then** `-crf 12` and `-preset ultrafast` appear on video encode; **no** `-crf 23` in the pipeline.
4. **Given** `render_reel(..., mode="preview")`, **when** complete, **then** `ffprobe` reports **720×1280**; **given** `mode="final"`, **then** **1080×1920** with `_mux_av` using `-crf 17` (final) / `-crf 20` (preview) and `+faststart+write_colr`.
5. **Given** two synthetic videos in a temp `Raw/` folder, **when** `analyze_reel`, **then** `primary_clip` is the longest file and `secondary_clips` lists remaining files sorted by `Path.name` with probed metadata.
6. **Given** a manifest with a `split_screen` segment (distinct top/bottom colors), **when** rendered, **then** output duration matches segment trim; top/bottom half pixels match respective sources; validator accepts segment without `ERR_CONSECUTIVE_BROLL`.
7. **Given** `analysis.words == []` and non-empty `narrative_captions`, **when** preview render + QA run, **then** caption overlay mask is non-empty, `qa_report.json` has `passed: true`, `export_srt` (final) includes narrative cues, and `_caption_timestamp` uses first narrative midpoint.
8. **Given** `info_card` with `cumulative_bullets: true`, **when** rasterizing at bullet-2 midpoint, **then** bullet-1 layer is still visible; **given** `style: "fullscreen_list"` with `rect: null`, **when** QA runs, **then** no false `QA_IG_*` / `QA_CHIN` on the scrim backdrop and title/bullet PNG layers are checked against safe zones; **given** `style: "floating"` `info_card` overlapping kinetic captions, **when** render runs, **then** captions remain visible (not suppressed).
9. **Given** a `speaker` segment with `source_path` pointing at a `secondary_clips` entry and trims within probed duration, **when** `validate_manifest` runs, **then** no `ERR_TRIM_BOUNDS`; **given** the same segment, **when** `map_words_to_output_timeline` runs, **then** primary-clip `analysis.words` are not mapped onto that segment.
10. **Given** `examples/reel2_golden_manifest.json` + sample analysis + broll index, **when** `uv run reel validate`, **then** exit **0**; **when** full test suite runs, **then** all RF-01–RF-06 tests still pass.
11. **Given** updated `Style/style-guide.md` and `make-reel` skill, **when** `test_packaging` runs, **then** documents mention Talking-Head vs Action Montage, multi-clip `Raw/<reel-folder>/`, `split_screen`, `narrative_captions`, `fullscreen_list` with `rect: null`, 18–28s montage pacing, and preserved RF-06 invariants (`@aarya.choudhary18`, B-roll local-only, export gate).

### Preserved Invariants

- ReelManifest **`schema_version": "3.0"`**; `extra="forbid"` on models; unknown JSON keys still rejected.
- **Output timeline** remains strict sum of segment `(end - start)`; rewinds **in-place** (no duration insert).
- **Validator HTTP/CLI behavior unchanged** for golden manifest: same issue codes for golden paths; additive rules only for new segment/overlay types.
- **Final segment** must remain `speaker` with `is_final_outro: true`; CTA window still checked via `ERR_OUTRO_SPLIT`.
- **Voice bus:** `-14 LUFS` two-pass `master_voice_audio` signature and behavior unchanged.
- **Forbidden FFmpeg:** no `drawtext`; no `-f concat` demuxer; segment join still `concat_av_segments` filter_complex.
- **RF-05 QA** strip labels and 540×960 cell layout unchanged; `report_passed` still ignores warnings-only.

### Negative / Out-of-Order Cases

- **Unknown `secondary_source_path`** not in `analysis.secondary_clips` or `primary_clip`:** validator emits `ERR_TRIM_BOUNDS` or new `ERR_UNKNOWN_SOURCE` only when probed duration unavailable—do not crash render; optional warning if path exists on disk but omitted from analysis (creator refreshed Raw after analyze).
- **`split_screen` with invalid `split_ratio`:** Pydantic/model validation or validator error before ffmpeg.
- **Overlapping `narrative_captions`:** validator `ERR_NARRATIVE_OVERLAP` (error).
- **Stale `analysis.json` without `secondary_clips`:** fingerprint mismatch forces re-analyze on next `analyze` (non-`force` still hits cache only when fingerprint matches).
- **Missing audio on split_screen top clip:** fall back to primary voiceover per approved default; if mux still silent, `_mux_video_with_audio` injects `anullsrc` (existing path).
- **Preview QA exit code 1:** unchanged RF-05 policy—layout collision is QA signal, not renderer crash.
- **Empty `narrative_captions` and empty `words`:** captions path copies video through; QA caption frame uses `duration * 0.25` fallback after narrative check.
- **`speaker` with `source_path` matching secondary clip but trims exceed probed duration:** `ERR_TRIM_BOUNDS` against resolved clip metadata.

## 4. Proposed Implementation Steps

| Step | Deliverable | Target files | Key edits |
|------|-------------|--------------|-----------|
| 1 | Intermediate encode constant | `media_prep.py` | Add `INTERMEDIATE_X264_VENC`; apply to `normalize_to_proxy`, `prep_speaker_av`, `concat_av_segments` argv (preserve function signatures, timeouts, LUFS path untouched). Bump `PROXY_NORM_VERSION` in `_proxy_cache_key` when intermediate policy changes. |
| 2 | Schema: analysis + manifest | `schema.py` | `AnalysisResult.secondary_clips: list[SourceClipInfo] = Field(default_factory=list)`; `NarrativeCaption` model; `ReelManifest.narrative_captions`; extend `TimelineSegment.type` with `"split_screen"`; fields `secondary_source_path`, `secondary_start`, `secondary_end`, `split_ratio` (0.3–0.7), `audio_mode`; `InfoCardOverlay.style`, `cumulative_bullets`. Extend `_segment_invariants` for `split_screen` (requires both paths, no broll id, pip `none`). **Keep** all existing exports and validators on other types. |
| 3 | Multi-clip analyze | `analyze.py` | After `_select_primary_clip`, enumerate other `VIDEO_EXTENSIONS` files, `probe_media`, sort by name, populate `secondary_clips`. Update `_input_fingerprint` to hash sorted sibling video SHA256s + new salt. |
| 4 | Validator | `validator.py` | Shared resolver: match `seg.source_path` / `secondary_source_path` to `[analysis.primary_clip, *analysis.secondary_clips]` by path or basename for **`speaker`** and **`split_screen`**. `_segment_source_duration` for `split_screen` (primary + secondary bounds); trim validation against resolved clip entries; `split_screen` counts as speaker anchor for `ERR_CONSECUTIVE_BROLL`; skip `ERR_SPEAKER_ANCHOR` per montage rule; `narrative_captions` timing, overlap, `WARN_CAPTION_WORD_COUNT`; `ERR_NARRATIVE_OVERLAP` for overlaps. **`fullscreen_list`** `info_card` with `rect: null` skips false `ERR_SAFE_ZONE` on scrim-only placement. |
| 5 | Framing filters | `render.py` | Refactor `build_segment_video_filter`: `standard_safe` → full canvas `increase,crop`; only `framed_4x3_top_header` uses `box_w/box_h` fill-crop + pad `0x141418`; `full_bleed_chin_safe` unchanged full bleed. Add `build_split_screen_video_filter` / branch in `_render_segment_mp4` (dual trim, scale/crop per pane, `vstack`, 4px `#111114` divider). Implement `audio_mode` matrix. Set `_PREVIEW_SIZE = (720, 1280)`. Apply `INTERMEDIATE_X264_VENC` on all intermediate encodes; `_mux_av` preview `crf=20`, final `crf=17`. |
| 6 | Overlay layout | `render.py` `_collect_timed_overlays` | Center hook badge in `[60,900]`; framed mode: header `y≈250–350`, hook `y≈370`; `standard_safe`/`full_bleed_chin_safe`: no top header band. CTA default `y≈1140–1380`, `x=60`, width 820. Pass `style` / cumulative timing into info-card branches. For **`fullscreen_list`**, mark **only** the full-canvas scrim layer `is_fullscreen_backdrop=True`; emit separate title/bullet compositing layers for QA PNGs. |
| 7 | Typography & captions | `captions.py` | Shared `_draw_stroked_shadowed_text` (Pillow `stroke_width`, Gaussian shadow); upgrade `_render_phrase_png` font_size `max(18, int(52*scale))`; gold `#FFD54F` highlights; `flash_suppression_windows` + **`fullscreen_list`** `info_card` intervals only (not `floating` `info_card`); `map_words_to_output_timeline()` maps words only when `speaker` `source_path` is `None` or matches `analysis.primary_clip.source_path`; add `narrative_caption_placements` merged into `active_caption_placements_at`, `render_kinetic_captions`, `export_srt` (accept `manifest` or parallel list); intermediate CRF 12 on caption ffmpeg pass. |
| 8 | Cards polish | `cards.py` | Redesign `render_hook_badge_png` (padding, shadow, 2-line wrap, max width 820); `render_flash_card_png` (vignette, `*emphasis*` parsing); `render_cta_png` (glass card, accent pill); `render_info_card_layers(..., style=..., cumulative metadata)` returning `InfoCardLayers` with optional **`title_layer`** for `fullscreen_list` (scrim vs foreground title/bullets). **Preserve** public helpers: `get_pip_rect`, `load_font`, `cover_title_placement`, `render_cover_jpg`, `dominant_color`. |
| 9 | QA | `qa.py` | `_caption_timestamp`: if no mapped words, use midpoint of first `manifest.narrative_captions[0]`; `fullscreen_list` handling: skip chin / IG false positives on `is_fullscreen_backdrop` scrim; QA title/bullet layers from `{label}.png`; respect `rect: null` on `fullscreen_list` (mirror `_flash_card_at_time` chin skip where applicable). |
| 10 | Creative docs | `Style/style-guide.md`, `GEMINI.md`, `.agents/skills/make-reel/SKILL.md` | Format decision tree (Talking-Head / Action Montage / framed 4:3); Step 1: multiple clips in `Raw/<reel-folder>/` expected for multi-angle / `split_screen` (via `analysis.secondary_clips`); Step 4: `split_screen`, `narrative_captions`, `fullscreen_list` with **`rect: null`**, pacing 18–28s; no CLI signature changes. |
| 11 | Tests | `tests/*.py` | See traceability table below; update `test_render_preview_dimensions` to `(720,1280)`; add framing regression, split_screen, secondary_clips, multi-clip speaker trim + word-mapping, narrative QA, cumulative/fullscreen_list tests; extend `test_media_prep.py` if `PROXY_NORM_VERSION` / intermediate argv changes. |

### Requirement traceability (Deliverables → tests)

| Req | Implementation anchor | Unit test(s) |
|-----|----------------------|--------------|
| R1 framing | `build_segment_video_filter`, `_collect_timed_overlays` | `test_standard_safe_fills_portrait_canvas`, update `test_framing_modes_param` |
| R2 encode | `INTERMEDIATE_X264_VENC`, `_mux_av`, `_PREVIEW_SIZE` | `test_intermediate_crf_12_not_23`, `test_render_preview_dimensions`, `test_render_final_dimensions_and_kit`, extend `test_media_prep.py` |
| R3 analyze | `analyze_reel`, `secondary_clips` | `test_analyze_secondary_clips_sorted` (extend `test_analyze.py`) |
| R3 split_screen | `_render_segment_mp4`, validator anchor | `test_split_screen_render_pixels`, `test_validator_split_screen_anchor` |
| R3 multi-clip speaker | `validator` clip resolver, `map_words_to_output_timeline` | `test_speaker_secondary_source_trim_bounds`, `test_words_not_mapped_to_secondary_speaker` |
| R4 narrative | `NarrativeCaption`, `captions.export_srt`, `active_caption_placements_at` | `test_narrative_captions_srt_and_mask`, `test_qa_caption_timestamp_narrative_fallback` |
| R4 typography | `_render_phrase_png` stroke/shadow | `test_caption_png_has_stroke_alpha` (PIL pixel or image size) |
| R4 suppression | `flash_suppression_windows` | `test_floating_info_card_does_not_suppress_captions`, `test_fullscreen_list_suppresses_captions` |
| R5 cards | `cards.render_*`, cumulative overlay timing, `title_layer` | `test_cumulative_info_card_bullets`, `test_fullscreen_list_qa_passes`, `test_fullscreen_list_title_layer_qa_png` |
| R5 CTA | `render_cta_png`, CTA placement | extend `test_cta_default_placement_inside_right_rail` |
| R6 docs | style-guide, SKILL, GEMINI | extend `test_packaging.py` content assertions |
| R7 regression | golden validate | `test_golden_manifest_validates_cleanly`, `test_golden_zero_errors` |

## 5. Verification, Risks & Rollback

### Verification

Run on Linux CI (offline synthetic media):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest -q
bash -n scripts/setup_laptop.sh
uv run reel validate \
  --manifest examples/reel2_golden_manifest.json \
  --analysis examples/reel2_sample_analysis.json \
  --broll-index examples/reel2_broll_index.json
```

Targeted during development:

```bash
uv run pytest tests/test_render.py tests/test_validator.py tests/test_analyze.py tests/test_qa.py tests/test_schema.py tests/test_media_prep.py -q
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **Larger preview (720×1280)** slows CI render | Keep synthetic clips short in fixtures; ultrafast intermediates limit cost; only assert dimensions + CRF in most tests. |
| **Cache dir growth** from CRF-12 proxies | `PROXY_NORM_VERSION` bump in `media_prep._proxy_cache_key` when intermediate policy changes. |
| **Montage manifests fail `ERR_SPEAKER_ANCHOR`** | Implement montage exemption; document in style-guide. |
| **`ERR_OUTRO_SPLIT` / final speaker** conflicts with montage bodies | Style-guide: montage reels still end with short `speaker` `is_final_outro` segment (can be silent trimmed primary). |
| **QA false positives on fullscreen scrim** | Scrim-only `is_fullscreen_backdrop`; `title_layer` + bullets in QA PNGs; `rect: null` validator/QA exemptions. |
| **Whisper words on wrong camera angle** | `map_words_to_output_timeline` primary-source guard on `speaker` segments. |
| **Floating info_card hides captions** | Suppression limited to `flash_card` + `fullscreen_list` only. |
| **Backward compatibility** | Defaults on new fields; golden examples untouched; pydantic `model_validate` on saved JSON without new keys. |
| **External timeout** (ffmpeg 600s) | Unchanged `_RENDER_TIMEOUT_SEC`; split_screen adds one graph per segment—monitor synthetic test runtime. |
| **Auth / DB** | N/A (local CLI). |

### Rollback

- Revert the RF-07 PR branch; no migrations or hosted state.
- Optional: restore `PROXY_NORM_VERSION` prior value if disk cache from CRF-12 proxies should be invalidated (document in PR if bumped).
- Golden fixtures and workflows untouched—rollback is binary git revert with no production deploy step (`deploy_mode: local`).