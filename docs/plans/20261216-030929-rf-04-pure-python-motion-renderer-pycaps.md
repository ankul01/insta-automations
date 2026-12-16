---
plan_id: 20261216-030929-rf-04-pure-python-motion-renderer-pycaps
status: draft
created_at: 2026-12-16T03:09:29Z
revised_at: 2026-12-16T18:30:14Z
---

> **Human Review Required:** This document is a draft technical plan. Review assumptions, acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-04: Pure-Python Motion Renderer (pycaps + Pillow/FFmpeg) & Publishing Kit Exporter

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- **Precondition:** RF-01 and RF-02 are merged on `main`. `src/reel_factory/schema.py`, `validator.py`, `cli.py` (`doctor`, `validate`, `prep`), `media_prep.py` (`probe_media`, `normalize_to_proxy`, `prep_speaker_av`, `master_voice_audio`, `concat_av_segments`), `examples/reel2_*`, and `tests/conftest.py` (system `ffmpeg`/`ffprobe` required; synthetic A/V fixtures) exist. RF-04 **adds** render modules and **extends** `cli.py` / `schema.py` (one optional field) / `pyproject.toml` without breaking RF-01/RF-02 tests or CLI behavior.
- **Human decisions (from `/revise`):**
  - **Preview mode:** `reel render --mode preview` writes **only** `work/<reel_id>/<reel_id>_preview.mp4` (under `_render_tmp` scratch rules below); **no** `Export/` publishing-kit artifacts (`.srt`, `_cards.txt`, `_cover.jpg`). Publishing kit is **final** mode only.
  - **Kinetic captions during B-roll:** Captions stay **active** whenever mapped narration words fall on the output timeline, including full-screen and PiP **b-roll** windows (J/L-cut audio overlap included). Suppress kinetic captions **only** during full-screen **`flash_card`** overlay windows. Position captions to stay clear of **`bottom_left`** PiP (shift upward or inset right as needed); **`top_left`** PiP may share the upper band with captions using safe-zone clamps.
  - **`montage_broll`:** Same decode/scale/PiP path as `broll` (validator-only semantic for consecutive-b-roll rules).
  - **`pycaps`:** **Pillow** phrase-chunk kinetic compositing is the **default reliable** engine in CI and production. Optional `[captions]` extra may enable `pycaps` when installed; if `uv lock` breaks with `pycaps` pinned, keep the extra **decoupled** from the universal dev lock and exercise the `pycaps` integration path in tests via **mock/patch** only. Default headless path uses `PictexSubtitleRenderer` when `pycaps` is explicitly opted in; never require Playwright/Chromium in CI. Env `REEL_CAPTION_RENDERER=css` selects `CssSubtitleRenderer` only when `pycaps` is installed and user accepts Chromium.
- **Symbol grounding:** Models and `validate_manifest()` match merged `schema.py`. Field names: `WordTiming.word`, `SourceClipInfo.source_path`, `BrollClipMeta.source_path`, `TimelineSegment.j_cut_lead_sec`, `pip_position`, `micro_zoom`, `is_final_outro`, `framing_mode`, `caption_highlights`, `cover_frame`, etc. RF-04 adds optional `TimelineSegment.speaker_sync_start: float | None = None` for B-roll PiP speaker sync (schema + validator additive only; default = segment output start mapped to primary clip time, clamped to `analysis.primary_clip.duration`).
- **Build / tooling:** **uv**, **pytest**, **ruff**, Python **3.12**, console entrypoint **`reel`** → `reel_factory.cli:app`, Hatchling **src layout** under `src/reel_factory/`.
- **Protected paths:** Do not modify `.github/workflows/**` or `.agent-factory.yml`.
- **FFmpeg discovery:** `render.py` and RF-02 `media_prep` both require **system** `ffmpeg` and `ffprobe` on `PATH` (`shutil.which`). **No** `imageio-ffmpeg` fallback; tests use `tests/conftest.py` guards and synthetic fixtures—**no** conditional ffprobe skips.
- **Dependencies:** Add runtime `pillow>=10.0`. Optional `[project.optional-dependencies] captions = ["pycaps>=<pinned>"]` only if `uv sync --group dev` lock resolution stays green on Python 3.12; otherwise document manual `uv sync --extra captions` and keep Pillow as sole default runtime caption path. **Do not** add Playwright to core dev deps. **Do not** add `imageio-ffmpeg` to dev deps.
- **RF-02 `media_prep.py` (preserve):** Do **not** overwrite or replace `media_prep.py`. Do **not** change `master_voice_audio(voice_wav, output_wav, sfx_cues, sfx_dir)` signature or downgrade its **two-pass** loudnorm/denoise/limiter pipeline. New code **assembles** timeline voice WAV with J-cut offsets, then **delegates** mastering to `master_voice_audio`. Reuse `normalize_to_proxy`, `prep_speaker_av`, and `concat_av_segments` for segment prep and A/V joins.
- **Work directory layout:** `work/<reel_id>/` holds `analysis.json`, `reel_manifest.json`, and other pipeline artifacts. **Never** purge or `rm -rf` `work/<reel_id>/`. Render scratch lives only under `work/<reel_id>/_render_tmp/` (create at run start; may delete **contents** of `_render_tmp` idempotently, not parent reel folder).
- **Segment join:** **Ban** FFmpeg **concat demuxer** (`-f concat`, stream-copy segment lists). Join rendered segment MP4s only via **`filter_complex` `concat`** using `media_prep.concat_av_segments()`.
- **Fonts:** OFL **sans bold** + **serif italic** under `assets/fonts/`. Resolve via packaged assets → `assets/fonts/` → platform lists → Pillow `load_default()`.
- **Media paths:** Speaker file = `analysis.primary_clip.source_path` (and per-segment `TimelineSegment.source_path` when set). B-roll file = resolved `BrollClipMeta.source_path` from `broll_index.clips[broll_clip_id]`. SFX = `assets/sfx/{kind}.wav` via RF-02 `_resolve_sfx_path()` (**strict**: missing/invalid kind **fails** render). Commit tiny **valid** default `assets/sfx/whoosh.wav` and `assets/sfx/pop.wav` for tests and real renders.
- **Output timeline:** Promote RF-01 validator helpers to public names in `validator.py` (`output_timeline`, `reel_duration`, `resolve_cta_start`, `output_to_source_in_speaker_segment`, `source_to_output_in_speaker_segment` or inverse as needed) without behavior changes; `render.py` / `captions.py` import public aliases only.
- **IG safe zone (1080×1920):** Kinetic captions clamp to `x in [60, 900]`, default band `y in [1090, 1480]` for `framed_4x3_top_header`; `full_bleed_chin_safe` uses `y in [250, 1480]` with `y >= chin_y_p95 + 40` when `analysis.face.chin_y_p95` is set. Cover title text draws in grid-safe upper band **`y in [260, 420]`** (not `y < 250`).
- **Framing (`framed_4x3_top_header` on 1080×1920):** True **horizontal 4:3** content frame (**`1080×810`** preferred, or **`960×720`** scaled), vertically placed approx **`y=260..1070`**, with `render_top_header_png` in the header band above the 4:3 window. Dedicated kinetic caption / lower-card band **`y=1090..1480`** (above the bottom **~400px** IG UI zone). **Not** portrait `810×1080`.
- **Rewinds:** Replace video **in-place** inside each rewind window `[at_sec, at_sec + duration_sec]` on the output timeline—**no** inserted duration that shifts downstream overlays, captions, or CTA.
- **B-roll PiP speaker source:** For `pip_position in {bottom_left, top_left}`, speaker PiP decodes from `analysis.primary_clip.source_path` starting at `segment.speaker_sync_start` if set, else default sync time derived from segment output offset clamped to primary duration.
- **Color / aesthetic constants:** Flash `#111114`, info cream `#F5F0E6`, hook badge `#B8292F`, warm parenting typography per `templates/captions.css`.

## 2. Scope and Non-Goals

- **In Scope:**
  1. `templates/captions.css` — warm parenting kinetic styles for optional `pycaps` (`.word`, `.word-being-narrated`, emphasis / highlight classes).
  2. `src/reel_factory/cards.py` — Pillow RGBA PNG/JPG renderers (headers, hook badge, flash/info/CTA cards, cover).
  3. `src/reel_factory/captions.py` — `export_srt`, `export_cards_txt`, `map_words_to_output_timeline`, `render_kinetic_captions` (**Pillow phrase-chunk default**; optional `pycaps` when installed).
  4. `src/reel_factory/timeline_audio.py` — **new** additive module: timeline voice-bus assembler (J-cut offsets, per-segment extract/align) → calls existing `media_prep.master_voice_audio(...)`.
  5. `src/reel_factory/render.py` — `RenderOutputs`, `render_reel(...)`, FFmpeg filter graphs (overlay-only text), preview/final modes, in-place rewinds, PiP, publishing kit export; uses `media_prep.concat_av_segments`, `prep_speaker_av`, `normalize_to_proxy`.
  6. `src/reel_factory/schema.py` — additive `TimelineSegment.speaker_sync_start: float | None = None` (+ minimal validator doc if needed).
  7. `src/reel_factory/cli.py` — add `reel render` subcommand; **preserve** `doctor`, `validate`, `prep`, and any RF-03+ commands if present on the branch.
  8. `pyproject.toml` — `pillow`, optional `[captions]` with lock-safe pinning; ship `templates/` via Hatch `force-include` or consistent repo-root resolution.
  9. `tests/test_render.py` — synthetic fixtures from `conftest`, graph assertions, PIL checks, ffprobe dimension probes (**always** when tools on PATH).
  10. Bundled fonts under `assets/fonts/`; committed valid `assets/sfx/whoosh.wav` and `assets/sfx/pop.wav`.

- **Non-Goals:**
  - Transcription, face detection, b-roll indexing, or LLM manifest authoring.
  - `ffmpeg drawtext` / `subtitles` filter for any on-screen text (explicitly forbidden).
  - Overwriting or refactoring RF-02 `media_prep.py` beyond what RF-04 calls.
  - FFmpeg concat demuxer (`-f concat -c copy`) for segment joins.
  - Playwright/Chromium in CI or hard `pycaps` dependency for `reel doctor`.
  - Changes to `.github/workflows/**`, `.agent-factory.yml`, or RF-01/RF-02 validator rule semantics (except additive `speaker_sync_start` field docs).
  - Cloud deploy / hosted rendering.

## 3. Acceptance Criteria

1. **Given** merged fixtures and `tests/conftest.py` synthetic media, **when** `uv run pytest tests/test_render.py`, **then** all tests pass offline with **system** `ffmpeg`/`ffprobe` (no skipped ffprobe cases).
2. **Given** a valid golden manifest + analysis + broll index, **when** `render_reel(..., mode="preview")`, **then** `work/<reel_id>/<reel_id>_preview.mp4` exists (scratch under `_render_tmp` only), `ffprobe` reports **540×960**; **when** `mode="final"`, **then** `Export/<reel_id>_final.mp4` is **1080×1920**, **30 fps**, **yuv420p**, and non-empty `Export/<reel_id>.srt`, `Export/<reel_id>_cards.txt`, `Export/<reel_id>_cover.jpg`.
3. **Given** manifests with `framing_mode` **`framed_4x3_top_header`** and **`full_bleed_chin_safe`**, **when** preview render runs, **then** both complete without exception; framed mode uses horizontal **4:3** geometry (e.g. **1080×810** in **`y≈260..1070`**) and does **not** use portrait **810×1080**.
4. **Given** any constructed ffmpeg filter graph or argv for the render pipeline, **when** asserted in tests, **then** **`drawtext` does not appear** (case-insensitive) and **concat demuxer** patterns (`-f concat`, `concat demuxer`) do **not** appear—joins use `filter_complex` `concat` via `concat_av_segments`.
5. **Given** a manifest that fails `validate_manifest()` with `severity == "error"`, **when** `render_reel` is invoked, **then** ffmpeg is **not** spawned and a clear error lists validation codes/messages (mock `subprocess.run`).
6. **Given** a manifest with a rewind window, **when** final render completes, **then** total output duration matches `reel_duration(manifest)` within frame tolerance (in-place rewind does not lengthen timeline).
7. **Given** `uv run ruff check .`, **then** exit code **0**.
8. **Given** `uv sync --group dev` on Python 3.12, **then** lock resolution succeeds without requiring the `captions` extra.

### Requirement traceability (Deliverables → tests)

| RF-04 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| D1 `templates/captions.css` | file on disk + optional pycaps load | CSS exists; `.word-being-narrated` + highlight selector present |
| D2 `cards.py` PNG APIs | `test_render.py` | Non-empty images; hook `#B8292F`; flash `#111114`; cover title bbox within `y∈[260,420]` |
| D3 `captions.py` exports | `export_srt`, `export_cards_txt` | SRT ≤4 words/line using `WordTiming.word`; cards txt lists overlays |
| D3 kinetic captions | `render_kinetic_captions` | Default Pillow 3–4 word phrase chunks; visible during b-roll window in fixture; suppressed during `flash_card` window; mocked `pycaps` path when optional extra tested |
| D4 `render.py` | `render_reel`, graph builder | Preview/final dimensions; framing modes; no `drawtext`; no concat demuxer; invalid manifest gate; in-place rewind duration |
| D4 audio | `timeline_audio` + `master_voice_audio` | Assembled voice WAV fed to **existing** `master_voice_audio`; mock asserts two-pass loudnorm keys present, not a simplified single-pass graph owned by RF-04 |
| D5 CLI | `cli.py` `render` | `CliRunner` success with mocked `render_reel`; `doctor`/`validate`/`prep` still registered |
| Constraints: no bottom-right PiP | `render.py` | PiP coords never bottom-right for allowed positions |
| Constraints: final outro unsplit | `render.py` | `is_final_outro` speaker segment has no duration-splitting filter on that segment |
| Constraints: CTA fade | overlay timing | CTA alpha fade uses `manifest.cta.fade_in_sec` (default 0.2) |
| Constraints: work dir | `render.py` | Does not delete `work/<reel_id>/analysis.json`; scratch only under `_render_tmp/` |
| Constraints: micro_zoom | `render.py` | `zoompan` graph includes 2× oversample + `fps=30:s={w}x{h}:d=1` when `micro_zoom` true |
| Constraints: SFX | `master_voice_audio` | Missing `assets/sfx/{kind}.wav` fails render per RF-02 validation |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

**Preserved invariants (RF-01 + RF-02 + RF-04):**

- `schema_version` must remain `"3.0"` for JSON inputs.
- `validate_manifest()` remains the single guardrail entry; `render_reel` must not bypass it.
- Output-timeline semantics for overlays/CTA/rewinds/SFX unchanged from RF-01 except **in-place** rewind video treatment (duration invariant).
- CLI subcommands `doctor`, `validate`, `prep` (and RF-03+ if merged) unchanged.
- `pip_position` never `bottom_right`; renderer errors if schema ever adds forbidden value.
- RF-02 `master_voice_audio` and `_resolve_sfx_path` behavior unchanged.

**Negative / out-of-order cases:**

- Missing media file → `RenderError` with path before ffmpeg.
- Missing `broll_index` when manifest has b-roll → abort with `ERR_MISSING_BROLL_INDEX` before ffmpeg.
- `pycaps` missing or broken → Pillow phrase-chunk path; render succeeds.
- ffmpeg nonzero exit → `RenderError` with stderr tail.
- Stale `_render_tmp` → clear **only** `work/<reel_id>/_render_tmp/` contents at run start.
- Missing SFX file for declared cue kind → `MediaPrepError` from `_resolve_sfx_path` (no silent skip).

### Step 0 — Dependency & packaging (`pyproject.toml`)

| Order | Action |
|------|--------|
| 0.1 | Add `pillow>=10.0` to `[project].dependencies`. |
| 0.2 | Add `[project.optional-dependencies] captions = ["pycaps>=<pinned>"]` **only if** `uv lock` / `uv sync --group dev` remain green; else omit pin from default lock and document opt-in install. |
| 0.3 | **Do not** add `imageio-ffmpeg`. |
| 0.4 | Configure Hatch to ship `templates/captions.css` (force-include or repo-root path resolved consistently from `captions.py`). |
| 0.5 | Preserve `[tool.ruff]` and `[tool.pytest.ini_options]`. |

### Step 1 — `templates/captions.css` (new file)

- Warm off-white default word color, sans-serif stack matching bundled Noto.
- `.word-being-narrated` — scale/pop for active word.
- `.word-emphasis` or `[data-highlight="true"]` — italic serif for `caption_highlights`.
- Minimal selectors for `PictexSubtitleRenderer` subset (avoid unsupported CSS).

### Step 2 — `src/reel_factory/cards.py` (new module)

**Shared helpers (module-private):**

- `load_font(role: Literal["sans_bold", "serif_italic"], size: int) -> ImageFont.FreeTypeFont`
- `measure_mixed_emphasis(text, emphasis_words: set[str]) -> layout metrics` wrapping to `width`.

**Public API:**

| Function | Behavior |
|----------|----------|
| `render_top_header_png(text, width) -> Image` | RGBA; centered bold sans; scale with canvas width. |
| `render_hook_badge_png(text) -> Image` | Pill `#B8292F`, white bold text. |
| `render_flash_card_png(text, size: tuple[int,int]) -> Image` | Full `#111114` plate; max ~6 words. |
| `render_info_card_layers(...) -> InfoCardLayers` | Cream `#F5F0E6` alpha 217 when semi-transparent; per-bullet PNGs. |
| `render_cta_png(handle, tagline) -> Image` | Lower-third RGBA CTA. |
| `render_cover_jpg(frame_path, title, out_path) -> Path` | Title in IG grid-safe band **`y=260..420`**, JPEG ~q90. |

**Invariant:** All on-screen text via Pillow only.

### Step 3 — `src/reel_factory/captions.py` (new module)

| Function | Behavior |
|----------|----------|
| `export_srt(words, out_path, max_words_per_line=4) -> Path` | SRT from `WordTiming.word` / `start` / `end`. |
| `export_cards_txt(manifest, out_path) -> Path` | Dump overlays, header/hook, highlights. |
| `map_words_to_output_timeline(analysis, manifest) -> list[WordTiming]` | Map each `analysis.words` entry through speaker segments to output times; include words during **b-roll** output windows when narration maps; exclude words only when no output mapping exists. |
| `render_kinetic_captions(video_path, analysis, manifest, out_path, *, template_css_path) -> Path` | **Default:** batch words into **3–4 word phrase** RGBA overlays (Pillow), composite with ffmpeg `overlay` + enable expressions; respect safe zones, chin rule, framed lower band, PiP avoidance. **Optional:** when `pycaps` import succeeds and env opts in, delegate to `CapsPipelineBuilder` + `PictexSubtitleRenderer` (or `REEL_CAPTION_RENDERER=css`). Suppress phrases overlapping **full-screen `flash_card`** overlay intervals only. |

### Step 4 — `src/reel_factory/timeline_audio.py` (new module; do not touch `media_prep.py`)

```text
assemble_voice_bus(
  manifest: ReelManifest,
  analysis: AnalysisResult,
  segment_av_paths: list[Path],  # per-segment proxies from render prep
  work_tmp: Path,
  *,
  sfx_cues: list[SfxCue],
  sfx_dir: Path,
) -> Path
```

- Extract per-segment audio (or reuse audio from `prep_speaker_av` outputs), align to **output** timeline with **J-cut**: shift segment *i+1* audio earlier by `segments[i+1].j_cut_lead_sec` while video cuts stay aligned in the video graph.
- Concat/adelay into a single timeline `voice_bus.wav` under `work_tmp`.
- Call **`media_prep.master_voice_audio(voice_bus, mastered_wav, sfx_cues, sfx_dir)`** unchanged (two-pass loudnorm, denoise, limiter, strict SFX paths).
- Rewind whoosh SFX come from `manifest.sfx_cues` / rewind cues—do not bypass `_resolve_sfx_path`.

### Step 5 — `src/reel_factory/render.py` (new module)

**Types:**

```python
@dataclass
class RenderOutputs:
    reel_id: str
    preview_mp4: Path | None
    final_mp4: Path | None
    srt: Path | None
    cards_txt: Path | None
    cover_jpg: Path | None
    work_dir: Path

class RenderError(Exception): ...
```

**`render_reel(...) -> RenderOutputs`:**

1. Parse JSON; optional `BrollIndex`; resolve manifest/analysis paths may live in `work/<reel_id>/`.
2. `validate_manifest(...)`; on error severity → `RenderError` (no ffmpeg).
3. `reel_id = manifest.reel_id`; `scratch = work_dir / reel_id / "_render_tmp"` (mkdir; optional clean **inside** scratch only).
4. **Canvas:** preview **540×960**, final **1080×1920**; scale overlays via `mode_width/1080`.
5. **Framing:**
   - `full_bleed_chin_safe`: 9:16 scale/crop; captions in chin-safe zones.
   - `framed_4x3_top_header`: horizontal **4:3** **`1080×810`** at **`y≈260..1070`**, header PNG above, captions/cards in **`y=1090..1480`**.
6. **Per-segment video** (each → normalized segment MP4 under scratch):
   - `speaker`: `prep_speaker_av` / trim; **`micro_zoom`**: scale 2× then `zoompan` with `fps=30:s={w}x{h}:d=1`, ease **1.0→1.07** over segment duration.
   - `broll` / `montage_broll`: trim `BrollClipMeta.source_path`; PiP from `primary_clip.source_path` at `speaker_sync_start` or default sync.
   - **Rewinds:** within fixed output window, overlay **reversed** subclip (and associated sfx cue)—**duration neutral**.
7. **Join segments** with **`media_prep.concat_av_segments(segment_paths, concat_out)`** only.
8. **Overlays:** `cards.py` PNGs on output timeline; info-card bullet stagger with ease-out.
9. **CTA:** On final `is_final_outro` speaker segment—continuous video; CTA overlay from `resolve_cta_start` with `cta.fade_in_sec`.
10. **Captions:** `render_kinetic_captions` on video (before final mux or last pass).
11. **Audio:** `timeline_audio.assemble_voice_bus` → mux AAC **`192k`**, video **`libx264`**, **`yuv420p`**, **`bt709`**, **`30 fps`**.
12. **Publishing (final only):** `export_srt`, `export_cards_txt`, `render_cover_jpg` from `cover_frame` still extract.

**Helpers:** `build_filter_complex(...)` pure function; assert no `drawtext` and no concat demuxer.

### Step 6 — `src/reel_factory/schema.py` (minimal additive)

- Add `speaker_sync_start: float | None = None` to `TimelineSegment`.
- Optional validator note/warn if sync time exceeds primary duration (no new error codes unless necessary).

### Step 7 — `src/reel_factory/cli.py` (additive)

- Register `reel render` with `--manifest`, `--analysis`, optional `--broll-index`, `--mode preview|final`.
- Default manifest/analysis under `work/<reel_id>/` when flags omitted (if consistent with RF-03 patterns on branch).
- Preserve **all** existing commands.

### Step 8 — `assets/fonts/`, `assets/sfx/`, tests

- OFL fonts + **valid** short `whoosh.wav` / `pop.wav`.
- `tests/test_render.py` uses `conftest` `synthetic_av_clip` / golden fixtures; extend with render-minimal manifest JSON if needed.

**Minimum tests:**

| Test | Assert |
|------|--------|
| `test_cards_hook_flash_colors` | Palettes + cover band |
| `test_export_srt_max_four_words` | `WordTiming.word` line breaks |
| `test_build_filter_graph_no_drawtext` | No `drawtext` |
| `test_no_concat_demuxer` | No `-f concat` demuxer in argv builders |
| `test_render_rejects_invalid_manifest` | No subprocess |
| `test_render_preview_dimensions` | 540×960 |
| `test_render_final_dimensions_and_kit` | 1080×1920 + sidecars |
| `test_framing_modes_param` | Both modes; 4:3 horizontal geometry marker in graph or probe |
| `test_rewind_preserves_duration` | Duration vs `reel_duration` |
| `test_cli_render_invokes_engine` | Mock `render_reel` |
| `test_pip_never_bottom_right` | Coordinates |
| `test_pillow_kinetic_phrase_chunks` | 3–4 words per overlay batch |
| `test_captions_during_broll_not_flash` | Caption enables in b-roll, off in flash window |
| `test_kinetic_caption_pycaps_mock` | Patched `pycaps` optional path |
| `test_work_dir_not_purged` | Parent manifest paths untouched |

### Step 9 — `validator.py` (minimal additive export)

- Public aliases: `output_timeline`, `reel_duration`, `resolve_cta_start`, `output_to_source_in_speaker_segment` (+ inverse helper if not already public).
- No rule semantic changes.

## 5. Verification, Risks & Rollback

### Verification

From repository root:

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_render.py -q
uv run pytest -q
# Optional local only when captions extra is lock-safe:
uv sync --extra captions
```

Local smoke (system `ffmpeg` + `ffprobe`):

```bash
uv run reel render \
  --manifest examples/reel2_golden_manifest.json \
  --analysis examples/reel2_sample_analysis.json \
  --broll-index examples/reel2_broll_index.json \
  --mode preview
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **RF-02 regression** | New `timeline_audio.py` only; call `media_prep` APIs verbatim; run full `pytest`. |
| **Work dir data loss** | Scratch confined to `_render_tmp/`; test asserts no deletion of sibling manifest files. |
| **Timeline drift (rewinds/J-cut)** | In-place rewind graph; unit-test duration; share validator timeline helpers. |
| **pycaps lock / Playwright** | Pillow default; optional extra; mock `pycaps` in tests. |
| **Framing mistakes** | Explicit 1080×810 @ y 260..1070; acceptance + graph/probe tests. |
| **FFmpeg concat demuxer** | Code review + `test_no_concat_demuxer`; mandate `concat_av_segments`. |
| **SFX strictness** | Committed valid defaults; tests use same paths as production. |
| **Float / sync drift** | Frame snap at 30 fps; `TRIM_TOLERANCE_SEC` from validator. |
| **External timeout** | Reuse RF-02 subprocess timeouts in called paths; wrap render-only invokes similarly. |

### Rollback

Revert the RF-04 PR. Remove `cards.py`, `captions.py`, `timeline_audio.py`, `render.py`, `templates/`, `reel render`, and RF-04 test fixtures. **`media_prep.py` stays** (RF-02). Revert optional `speaker_sync_start` schema field if undesired. `Export/` and `work/` remain gitignored artifacts. RF-01/RF-02 CLI and validator remain usable without rendering.