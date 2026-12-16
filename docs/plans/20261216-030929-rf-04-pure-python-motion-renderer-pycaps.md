---
plan_id: 20261216-030929-rf-04-pure-python-motion-renderer-pycaps
status: draft
created_at: 2026-12-16T03:09:29Z
---

> **Human Review Required:** This document is a draft technical plan. Review assumptions, acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-04: Pure-Python Motion Renderer (pycaps + Pillow/FFmpeg) & Publishing Kit Exporter

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- Should `reel render --mode preview` write **only** `work/<reel_id>/<reel_id>_preview.mp4` and skip `Export/` publishing-kit artifacts (`.srt`, `_cards.txt`, `_cover.jpg`)? *(Recommended default: yes — publishing kit is **final** mode only; preview is a fast visual check.)*
- During full-screen **b-roll** output windows (including PiP layouts), should kinetic captions be **hidden** even if `analysis.words` map into that window via J/L-cut audio overlap? *(Recommended default: hide kinetic captions whenever the active segment `type != "speaker"`; cards/overlays still render per manifest.)*
- For `montage_broll` segments, should the renderer treat them as a **single** trimmed b-roll clip (`broll_clip_id` + `start`/`end`) identical to `broll` video plumbing (validator-only semantic for consecutive-broll rules)? *(Recommended default: yes — same decode/scale/PiP path as `broll`.)*
- When `[captions]` extra is installed, which `pycaps` backend should run by default in headless CI? *(Recommended default: `PictexSubtitleRenderer` first; fall back to `CssSubtitleRenderer` only if explicitly requested via env `REEL_CAPTION_RENDERER=css`, because Playwright/Chromium is not a CI dependency.)*

### Assumptions

- **Precondition:** RF-01 (`plan/20261216-025015-python-package-scaffold-reelmanifest-v3`) is merged or present on the integration branch so `src/reel_factory/schema.py`, `validator.py`, `cli.py`, and `examples/reel2_*` fixtures exist. RF-04 **adds** render modules and **extends** `cli.py` / `pyproject.toml` without breaking RF-01 exports or tests.
- **Symbol grounding:** All models (`ReelManifest`, `AnalysisResult`, `BrollIndex`, `WordTiming`, `TimelineSegment`, `OverlayItem`, `CoverSpec`, `CtaSpec`, etc.) and `validate_manifest()` match the RF-01 draft plan / merged `schema.py`. Field names used below (`j_cut_lead_sec`, `pip_position`, `micro_zoom`, `is_final_outro`, `framing_mode`, `caption_highlights`, `cover_frame`) are exactly those named in RF-01.
- **Build / tooling:** Project uses **uv**, **pytest** (`tests/`), **ruff** (`pyproject.toml`), Python **3.12**, console entrypoint **`reel`** → `reel_factory.cli:app`, and Hatchling **src layout** under `src/reel_factory/` per RF-01.
- **Protected paths:** Do not modify `.github/workflows/**` or `.agent-factory.yml` (per `.agent-factory.yml` `protected_paths`).
- **FFmpeg discovery:** `render.py` resolves binaries via `shutil.which("ffmpeg")` / `which("ffprobe")`, falling back to `imageio_ffmpeg.get_ffmpeg_exe()` for the ffmpeg binary when system ffmpeg is absent (enables e2e tests in stock CI without workflow edits). `ffprobe` remains required for e2e probes; tests skip probe-heavy cases when only the imageio ffmpeg stub is available, but filter-graph tests always run.
- **Dependencies:** Add runtime `pillow>=10.0`. Add optional `[project.optional-dependencies] captions = ["pycaps>=0.3"]` (pin exact minimum after `uv add --optional captions pycaps` smoke on Linux Python 3.12; if wheel fails on macOS, keep optional extra and document in README comment in `pyproject.toml`). Add dev `imageio-ffmpeg>=0.5` for bundled ffmpeg in tests. **Do not** add Playwright to core dev deps.
- **Fonts:** Commit OFL-licensed **sans bold** + **serif italic** under `assets/fonts/` (e.g. `NotoSans-Bold.ttf`, `Lora-Italic.ttf`). `cards.py` / caption fallback resolve via packaged assets, then `assets/fonts/`, then platform lists (`fc-list` / macOS paths) with deterministic fallback to Pillow `load_default()`.
- **Media paths:** Speaker primary file = `analysis.primary_clip` path field from RF-01 `SourceClipInfo` (and per-segment `TimelineSegment.source_path` when set). B-roll file = `Path("Broll") / f"{broll_clip_id}.mp4"` unless merged `BrollClipMeta` exposes an explicit path field (use schema truth). SFX = `assets/sfx/{whoosh|pop}.wav` (committed short silent or synthetic fixtures for tests).
- **Output timeline:** Reuse RF-01 validator helpers (`_output_timeline`, `_reel_duration`, `_resolve_cta_start`, `_output_to_source_in_speaker_segment`) by **promoting** them to public names in `validator.py` (`output_timeline`, `reel_duration`, `resolve_cta_start`, `output_to_source_in_speaker_segment`) without changing behavior; `render.py` imports the public aliases only.
- **IG safe zone (1080×1920 overlay space):** Kinetic caption fallback clamps to `x in [60, 900]`, `y in [250, 1480]`, and when `analysis.face.chin_y_p95` is set, `y >= chin_y_p95 + 40` for lower placement (mirrors validator chin rule).
- **Color / aesthetic constants:** Flash `#111114`, info cream `#F5F0E6`, hook badge `#B8292F`, warm parenting typography per `templates/captions.css`.

## 2. Scope and Non-Goals

- **In Scope:**
  1. `templates/captions.css` — warm parenting kinetic styles for `pycaps` (`.word`, `.word-being-narrated`, emphasis / highlight classes).
  2. `src/reel_factory/cards.py` — Pillow RGBA PNG/JPG renderers listed in RF-04 (headers, hook badge, flash/info/CTA cards, cover).
  3. `src/reel_factory/captions.py` — `export_srt`, `export_cards_txt`, `render_kinetic_captions` with `pycaps` + Pillow fallback.
  4. `src/reel_factory/media_prep.py` — `master_voice_audio(...)` (-14 LUFS voice bus, SFX mix) invoked by `render.py`.
  5. `src/reel_factory/render.py` — `RenderOutputs`, `render_reel(...)`, FFmpeg graph builder (overlay-only text), preview/final modes, publishing kit export.
  6. `src/reel_factory/cli.py` — add `reel render` subcommand (preserve `doctor`, `validate`).
  7. `pyproject.toml` — `pillow`, optional `[captions]`, dev `imageio-ffmpeg`; include `templates/` in wheel via Hatch `force-include` or package data config.
  8. `tests/test_render.py` — offline synthetic fixtures, graph assertions, PIL unit checks, conditional e2e mp4 probes.
  9. Bundled fonts under `assets/fonts/` (binary assets allowed for this deliverable).

- **Non-Goals:**
  - Transcription, face detection, b-roll indexing, or LLM manifest authoring.
  - `ffmpeg drawtext` / `subtitles` filter for any on-screen text (explicitly forbidden).
  - Playwright/Chromium setup in CI or `reel doctor` hard dependency on `pycaps`.
  - Changes to `.github/workflows/**`, `.agent-factory.yml`, or RF-01 validator rule semantics.
  - Cloud deploy / hosted rendering.

## 3. Acceptance Criteria

1. **Given** RF-01 fixtures and synthetic media generated in tests, **when** `uv run pytest tests/test_render.py`, **then** all tests pass without network access; e2e cases exercise ffmpeg (system or `imageio-ffmpeg`).
2. **Given** a valid golden manifest + analysis + broll index, **when** `render_reel(..., mode="preview")`, **then** `work/<reel_id>/<reel_id>_preview.mp4` exists, `ffprobe` reports **540×960** video; **when** `mode="final"`, **then** `Export/<reel_id>_final.mp4` is **1080×1920**, **30 fps**, **yuv420p**, and non-empty `Export/<reel_id>.srt`, `Export/<reel_id>_cards.txt`, `Export/<reel_id>_cover.jpg`.
3. **Given** manifests with `framing_mode` **`framed_4x3_top_header`** and **`full_bleed_chin_safe`**, **when** preview render runs, **then** both complete without exception (two parametrized tests).
4. **Given** any constructed ffmpeg filter graph string for the render pipeline, **when** asserted in tests, **then** **`drawtext` does not appear** (case-insensitive) anywhere in the graph or CLI `-vf`/`-filter_complex` arguments.
5. **Given** a manifest that fails `validate_manifest()` with `severity == "error"`, **when** `render_reel` is invoked, **then** ffmpeg is **not** spawned and a clear error lists validation codes/messages (test via mock `subprocess.run`).
6. **Given** `uv run ruff check .`, **then** exit code **0**.

### Requirement traceability (Deliverables → tests)

| RF-04 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| D1 `templates/captions.css` | file on disk + loaded in captions | CSS file exists; contains selectors `.word-being-narrated` and highlight class referenced by renderer |
| D2 `cards.py` PNG APIs | `test_render.py` | Each renderer returns non-empty `Image`/`bytes`; hook badge pixel spot-check at `#B8292F`; flash at `#111114` |
| D3 `captions.py` exports | `export_srt`, `export_cards_txt` | SRT obeys ≤4 words/line; cards txt includes overlay titles/text |
| D3 kinetic captions | `render_kinetic_captions` | With `pycaps` absent, fallback path runs; patched `pycaps` import exercises primary path |
| D4 `render.py` | `render_reel`, graph builder | Preview/final resolution; both framing modes; no `drawtext`; invalid manifest gate |
| D4 audio | `media_prep.master_voice_audio` | Output WAV/MP3 exists; mocked `ffmpeg`/loudnorm invocation contains `loudnorm=I=-14` |
| D5 CLI | `cli.py` `render` | `CliRunner` success path with mocked `render_reel` |
| Constraints: no bottom-right PiP | `render.py` | Assert PiP coords never place box in bottom-right quadrant for allowed positions only |
| Constraints: final outro unsplit | `render.py` | Final segment with `is_final_outro` is single continuous speaker clip in graph (no split filter on that segment) |
| Constraints: CTA fade | overlay timing | CTA PNG alpha fade uses `manifest.cta.fade_in_sec` (default 0.2) over moving video |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

**Preserved invariants (RF-01 + RF-04):**

- `schema_version` must remain `"3.0"` for JSON inputs.
- `validate_manifest()` remains the single guardrail entry; `render_reel` must not bypass it.
- Output-timeline semantics for overlays/CTA/rewinds/SFX unchanged from RF-01.
- CLI subcommands `doctor` and `validate` behavior and exit codes unchanged.
- `pip_position` never accepts `bottom_right`; renderer must **ignore or error** if future schema ever added forbidden value (today schema allows only `none|bottom_left|top_left`).

**Negative / out-of-order cases:**

- Missing media file → raise `RenderError` with path before ffmpeg (ENOENT-style message).
- Missing `broll_index` when manifest has b-roll segments → same as validate: abort before ffmpeg with `ERR_MISSING_BROLL_INDEX`.
- `pycaps` import/runtime failure → log warning, Pillow kinetic fallback, render succeeds.
- ffmpeg nonzero exit → surface stderr tail in `RenderError`.
- Stale/corrupt work dir → `render_reel` uses `work/<reel_id>/` and may `rm -rf` idempotent subdir at start of run (document in docstring).
- Rewind `whoosh` missing file → skip SFX with warning in `media_prep`, do not fail entire render (warning only).

### Step 0 — Dependency & packaging (`pyproject.toml`)

| Order | Action |
|------|--------|
| 0.1 | Add `pillow>=10.0` to `[project].dependencies` (keep existing RF-01 deps). |
| 0.2 | Add `[project.optional-dependencies] captions = ["pycaps>=<pinned>"]` — pin after local install test. |
| 0.3 | Add `imageio-ffmpeg>=0.5` to `[dependency-groups] dev`. |
| 0.4 | Configure Hatch to ship `templates/captions.css` (e.g. `[tool.hatch.build.targets.wheel.force-include]` mapping `templates` → `reel_factory/templates` **or** keep repo-root `templates/` and resolve path from `render.py` via `importlib.resources` / `Path(__file__).resolve().parents[2]` — pick one approach and use consistently in `captions.py`). |
| 0.5 | Preserve `[tool.ruff]` and `[tool.pytest.ini_options]`. |

### Step 1 — `templates/captions.css` (new file)

- Warm off-white default word color, sans-serif stack matching bundled Noto.
- `.word-being-narrated` — scale/pop (`transform` / `font-size` / `color` warm accent) for active word.
- `.word-emphasis` or `[data-highlight="true"]` — italic serif, accent color for `manifest.caption_highlights` matches.
- Keep selectors minimal for `PictexSubtitleRenderer` CSS subset (avoid unsupported `text-transform` per pycaps docs).

### Step 2 — `src/reel_factory/cards.py` (new module)

**Shared helpers (module-private):**

- `load_font(role: Literal["sans_bold", "serif_italic"], size: int) -> ImageFont.FreeTypeFont`
- `measure_mixed_emphasis(text, emphasis_words: set[str]) -> layout metrics` wrapping long lines to `width`.

**Public API (exact signatures per RF-04):**

| Function | Behavior |
|----------|----------|
| `render_top_header_png(text, width) -> Image` | RGBA; centered bold sans; height ~120–160px at 1080 reference width, scale with `width`. |
| `render_hook_badge_png(text) -> Image` | Rounded pill `#B8292F`, white bold text, horizontal padding. |
| `render_flash_card_png(text, size: tuple[int,int]) -> Image` | Full `#111114` RGBA plate; large centered white text, max 6 words. |
| `render_info_card_layers(title, bullets, size, semi_transparent=True) -> InfoCardLayers` | Dataclass: `background: Image`, `title: Image`, `bullet_images: list[Image]`; cream `#F5F0E6` background alpha 217 if semi_transparent else 255; per-bullet PNG for timed overlay entrances. |
| `render_cta_png(handle, tagline) -> Image` | Lower-third styled CTA, transparent RGBA. |
| `render_cover_jpg(frame_path, title, out_path) -> Path` | Open frame still, draw title in top safe band (y < 250), save JPEG quality ~90. |

**Invariant:** All text drawing uses Pillow only.

### Step 3 — `src/reel_factory/captions.py` (new module)

| Function | Behavior |
|----------|----------|
| `export_srt(words: list[WordTiming], out_path: Path, max_words_per_line: int = 4) -> Path` | Map RF-01 `WordTiming` start/end/text to SRT entries; line breaks after `max_words_per_line`. |
| `export_cards_txt(manifest: ReelManifest, out_path: Path) -> Path` | Human-readable dump of flash/info/cta overlays + header/hook strings + caption highlight list. |
| `map_words_to_output_timeline(analysis, manifest) -> list[WordTiming]` | **New helper:** for each word in `analysis.words`, find speaker segment whose source range contains word time; map to output time via `output_to_source_in_speaker_segment` inverse; drop words with no speaker mapping (per clarifying default, b-roll windows omit captions). |
| `render_kinetic_captions(video_path, analysis, manifest, out_path, *, template_css_path) -> Path` | **Primary:** if `importlib.util.find_spec("pycaps")`, build pipeline with `CapsPipelineBuilder` (or minimal equivalent API from installed `pycaps`), `PictexSubtitleRenderer()` unless `REEL_CAPTION_RENDERER=css`, load `templates/captions.css`, feed mapped words + highlight tags from `manifest.caption_highlights`. **Fallback:** generate per-word/per-line RGBA PNGs with Pillow (active word styling), composite via ffmpeg `overlay` with enable expressions from word timings; clamp positions to IG safe zone + chin rule. Input is intermediate silent video `video_path`; output captioned video at `out_path`. |

**pycaps integration notes (implementation-time):**

- Apply CSS **after** setting `PictexSubtitleRenderer` (pycaps #25 behavior) or call `add_css` post-renderer switch.
- Do not invoke Playwright in default/CI path.

### Step 4 — `src/reel_factory/media_prep.py` (new module)

```text
master_voice_audio(
  manifest: ReelManifest,
  analysis: AnalysisResult,
  segment_media: list[PreparedSegment],  # built by render.py
  work_dir: Path,
  *,
  target_lufs: float = -14.0,
) -> Path
```

- Extract and concat segment audio to output timeline, applying **J-cut** by shifting segment *i+1* audio earlier by `segments[i+1].j_cut_lead_sec` (field on receiving segment per RF-01) while keeping video cuts aligned per render video graph.
- Apply `ffmpeg` `loudnorm=I=-14:TP=-1.5:LRA=11` (or `ffmpeg-normalize` equivalent single-pass) to voice bus.
- Mix `manifest.sfx_cues` and rewind `whoosh` from `assets/sfx/` at `at_sec` with `gain_db`.
- Return path to final AAC-ready WAV/MP4 audio muxed later by `render.py`.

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

**`render_reel(manifest_path, analysis_path, broll_index_path=None, mode, export_dir=Path("Export"), work_dir=Path("work")) -> RenderOutputs`:**

1. Parse JSON → models; load optional `BrollIndex`.
2. `issues = validate_manifest(...)`; if any `severity == "error"`, raise `RenderError` formatted table of codes (no ffmpeg).
3. `reel_id = manifest.reel_id` (or from manifest field defined in RF-01).
4. Ensure `work_dir/reel_id/` exists; purge stale intermediates.
5. **Canvas geometry** from `mode`: preview `540×960`, final `1080×1920` (scale all overlay PNGs and rects proportionally from 1080×1920 manifest space using scale factor `mode_width/1080`).
6. **Framing:**
   - `full_bleed_chin_safe`: scale+crop speaker/broll to 9:16; place captions/cards using safe zone + chin clamp.
   - `framed_4x3_top_header`: letterbox centered 4:3 (`810×1080` on 1080×1920), `render_top_header_png(manifest.top_header_text)`, dedicated lower band for captions/cards below 4:3 box.
7. **Video graph (per segment, concat demuxer):**
   - `speaker`: trim source, optional `micro_zoom` via `zoompan` or `scale` keyframes `1.0→1.07` eased over segment output duration when `segment.micro_zoom`.
   - `broll` / `montage_broll`: full-frame b-roll trim; if `pip_position in {bottom_left, top_left}`, overlay rounded speaker PiP (pre-render rounded mask PNG once) — **never** bottom-right.
   - `rewinds`: on output window, insert reversed segment subclip + `whoosh` SFX reference.
8. **Overlays:** For each active `OverlayItem` on output timeline, pick PNG from `cards.py`; position via `rect` or semantic defaults; **info_card** bullets use separate PNGs timed to each `TimedBullet.start/end` with cubic ease-out `overlay` expression `ease_out(t0,dur)` on x or y offset.
9. **CTA:** On final **speaker** segment with `is_final_outro`, keep continuous video (no split); overlay `render_cta_png` from `resolve_cta_start(manifest)` to `reel_duration` with alpha fade-in over first `cta.fade_in_sec` (default 0.2) on **live** footage.
10. **Captions:** Call `render_kinetic_captions` on concatenated silent video before final audio mux (or last video pass).
11. **Audio:** `master_voice_audio`; mux with `ffmpeg` (`-c:v libx264`, preview `preset=veryfast`, final `crf=17`, `-r 30`, `-pix_fmt yuv420p`, `-colorspace bt709`, `-c:a aac -b:a 192k`).
12. **Publishing (final only):** `export_srt(map_words...)`, `export_cards_txt`, `render_cover_jpg` using `manifest.cover_frame` still extracted via `ffmpeg -ss timestamp_sec -i source_path -frames:v 1`.

**Helper:** `build_filter_complex(...) -> str` pure function exercised by tests for `drawtext` absence.

### Step 6 — `src/reel_factory/cli.py` (additive edit)

- Register `@app.command("render")` with options:
  - `--manifest` / `--analysis` (required `Path`)
  - `--broll-index` optional `Path`
  - `--mode` `click.Choice(["preview", "final"])` or `typer.Option` literal
- Call `render_reel(...)`; print `RenderOutputs` paths with Rich; exit **1** on `RenderError`, **0** on success.
- **Preserve** existing `doctor` and `validate` commands and `app` configuration.

### Step 7 — `assets/fonts/` and test fixtures

- Add OFL fonts (binary) + keep `assets/sfx/` whoosh/pop short WAVs for tests.
- `tests/test_render.py` uses `tmp_path` and `ffmpeg` lavfi:

```text
lavfi -f lavfi -i color=c=black:s=640x480:d=2 -f lavfi -i sine=f=440:d=2
```

to synthesize primary and b-roll clips; minimal manifest/analysis JSON **inline** or under `tests/fixtures/render_minimal.json` (new).

**`tests/test_render.py` cases (minimum):**

| Test | Assert |
|------|--------|
| `test_cards_hook_flash_colors` | PNG palettes |
| `test_export_srt_max_four_words` | line word counts |
| `test_build_filter_graph_no_drawtext` | parametrized graphs |
| `test_render_rejects_invalid_manifest` | mock subprocess not called |
| `test_render_preview_dimensions` | ffprobe 540×960 |
| `test_render_final_dimensions_and_kit` | 1080×1920, 30fps, yuv420p; sidecar files non-empty |
| `test_framing_modes_param` | both `framing_mode` values |
| `test_cli_render_invokes_engine` | mock `render_reel` |
| `test_pip_never_bottom_right` | graph coordinates |
| `test_kinetic_caption_fallback_without_pycaps` | monkeypatch import failure |

### Step 8 — `validator.py` (minimal additive export)

- Add public aliases: `output_timeline = _output_timeline`, etc., listed in Step 0 assumptions.
- No rule changes; existing RF-01 tests must remain green.

## 5. Verification, Risks & Rollback

### Verification

From repository root (extends `.agent-factory.yml`):

```bash
uv sync --group dev
uv sync --extra captions   # optional local check with pycaps
uv run ruff check .
uv run pytest tests/test_render.py -q
uv run pytest -q
```

Local full render smoke (requires ffmpeg + ffprobe on PATH):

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
| **RF-01 not merged** | Land RF-01 first or rebase RF-04 onto that branch; plan preconditions list required modules. |
| **Auth / authorization** | Local CLI only; no multi-tenant access control in this PR. |
| **External timeout** | Wrap ffmpeg subprocess with `timeout=300` per invocation; kill on hang in tests. |
| **pycaps / Playwright** | Default `PictexSubtitleRenderer`; Pillow fallback always available; `[captions]` optional. |
| **Schema / migration** | No DB; manifest v3.0 only; render refuses unknown versions at parse time. |
| **Backward compatibility** | N/A (greenfield). Publishing kit filenames are new exports under `Export/`. |
| **CI without system ffmpeg** | `imageio-ffmpeg` for encode; skip ffprobe-only assertions when probe binary missing. |
| **Font licensing** | OFL fonts only in repo; document attribution in `assets/fonts/README.txt` (optional one-file). |
| **Float / sync drift** | Use same `TRIM_TOLERANCE_SEC` when mapping words; snap overlay enables to frame boundaries (`fps=30`). |
| **L-cut / J-cut complexity** | Implement audio lead first with golden-ear manual check; unit-test offset math independently. |

### Rollback

Revert the RF-04 PR. Remove `cards.py`, `captions.py`, `render.py`, `media_prep.py`, `templates/`, and `reel render` CLI. `Export/` and `work/` remain gitignored artifacts. No database or hosted state. RF-01 validator/CLI remain usable without rendering.