---
plan_id: 20261216-030925-rf-05-automated-visual-qa-strip-instagra
status: draft
created_at: 2026-12-16T03:09:25Z
revised_at: 2026-12-16T18:30:56Z
---

> **Human Review Required:** This document is a draft technical plan. Review clarifying questions (recommended defaults), acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-05: Automated Visual QA Strip & Instagram Reels Safe-Zone Collision Detector

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- **Upstream dependency (RF-01):** Merged scaffold provides `src/reel_factory/schema.py` with `ReelManifest`, `AnalysisResult`, `OverlayRect`, `TimelineSegment`, `OverlayItem`, and `FaceMetrics` (`chin_y_p95: int | None`), plus `src/reel_factory/validator.py` output-timeline helpers (`_output_timeline`, `_reel_duration`, `_resolve_cta_start` or their public re-exports). RF-05 imports these models and reuses the same **1080×1920** overlay coordinate space and IG safe-zone semantics already encoded in `ERR_SAFE_ZONE` / `ERR_CHIN_OVERLAP` (top `y < 250`, bottom `y > 1480`, left `x < 60`, right rail `x > 900` with `y >= 900`; chin line at `chin_y_p95 + 40` when `framing_mode == "full_bleed_chin_safe"`).
- **Upstream dependency (RF-04):** `depends_on_plan` `20261216-030929-rf-04-pure-python-motion-renderer-pycaps` lands preview rendering and PiP geometry before RF-05 Wave-1.
- **`src/reel_factory/render.py` exists** (from RF-04 / prior render waves). RF-05 **extends** preview mode to export overlay alpha masks and auto-run QA; it does not reimplement the motion renderer or ffmpeg filter graph.
- **Strip slots:** Always emit six labeled cells in the **3×2** contact sheet; use reel midpoint or nearest segment midpoint for missing manifest signals and keep canonical labels so layout stays stable for human review.
- **Preview render exit codes:** `reel render --mode preview` exits **1** when QA reports `passed == False` (mirrors `reel qa`); `--skip-qa` restores exit **0** for broken local environments.
- **Alpha visibility threshold:** Pixels with overlay alpha **≥ 128** on an 8-bit mask count as violations (ignores faint anti-aliasing).
- **Overlay mask layout:** Fixed directory `{preview_stem}_overlay_mask/` with one PNG per QA strip label (`hook`, `caption`, `broll_pip`, `info_card`, `cta`, `cover`). Preview render **must** write all six masks at the QA timestamps so production preview paths exercise alpha collision with zero `QA_MASK_MISSING` warnings. Standalone `reel qa` without mask files emits **warning** `QA_MASK_MISSING` per missing file; `passed` remains **True** when there are zero **error**-severity violations.
- **Canonical QA artifact paths:** Both `reel qa` (default `--out-dir`) and `reel render --mode preview` write `qa_strip.jpg`, `qa_ig_mask.jpg`, and `qa_report.json` directly under the preview work directory (e.g. `work/<reel_id>/`, same as `video_path.parent`) for RF-06 consumption.
- **`qa_ig_mask.jpg`:** Full **3×2** grid matching `qa_strip.jpg`, with semi-transparent red IG dead-zone overlay and green `chin_y_p95 + 40` guideline drawn on **every** cell (not hook-only).
- **PiP rectangles (canonical, shared with `render.py`):** `bottom_left`: `x` 60–340, `y` 1080–1360; `top_left`: `x` 60–340, `y` 260–540. Import `get_pip_rect(segment)` or equivalent from `render.py` when available — do not duplicate divergent geometry.
- **`QA_CHIN` scope:** Enforce chin guideline only on **non-`flash_card`** overlays active during **`speaker`** segments in `full_bleed_chin_safe` mode. **Do not** apply `QA_CHIN` to B-roll PiP rects (speaker is inside PiP on cutaways, not full-bleed behind it). Alpha-mask chin pixel checks run on **speaker**-segment sampled frames only.
- **Caption timestamp:** `ReelManifest.caption_highlights` is `list[str]` (not timed). Select `caption` QA time from the output-timeline midpoint of the first mapped `WordTiming` in `analysis.words` on a `speaker` segment (prefer word matching a `caption_highlights` entry, else first mapped word, else `min(2.0, reel_duration * 0.25)`).
- **Runtime deps added in `pyproject.toml` (additively):** `pydantic>=2.7` (if not already present), `pillow>=10.0`, `numpy>=1.26`, `typer>=0.12`, `rich>=13.7`. Frame extraction uses **`ffmpeg` / `ffprobe` subprocess** (already required by `reel doctor`) with a **30s** `subprocess` timeout per frame extraction; tests use `tests/conftest.py` fixtures to exercise real `ffmpeg` where available.
- **Preview scale:** Internal geometry for rects and dead zones remains **1080×1920**; preview frames are **540×960** (`scale_x = scale_y = 0.5`). Rect tests scale overlay coordinates into preview space before intersection; mask tests rasterize dead zones and chin band at preview resolution.
- **CLI preservation:** Existing subcommands remain unchanged in name and semantics: `doctor`, `validate`, `prep`, `analyze`, `broll-prep`, `render`, plus new `qa`.
- **QaReport JSON** is written with `model_dump(mode="json")` if implemented as Pydantic models, or an equivalent `dataclasses.asdict` + `json.dumps` with `Path` serialized as strings.

## 2. Scope and Non-Goals

- **In Scope:**
  - New module `src/reel_factory/qa.py` with IG dead-zone constants, mask rasterization, frame sampling, contact-sheet and IG-mask image artifacts, collision engine, and `generate_qa_artifacts(...) -> QaReport`.
  - New types in `qa.py` (or re-exported from `src/reel_factory/__init__.py`): `QaViolation`, `QaReport` with fields matching the requirement (`passed`, `violations`, artifact paths).
  - CLI subcommand `reel qa` in `src/reel_factory/cli.py` and preview integration in `src/reel_factory/render.py` (overlay alpha-mask export at six QA timestamps, `--skip-qa`, exit codes, prominent `qa_ig_mask.jpg` path logging).
  - Offline tests in `tests/test_qa.py` covering pass case (with six alpha masks present), three synthetic failure geometries from acceptance criteria, right-rail failure via rect and alpha mask, and artifact file presence.
  - Declare any new third-party dependencies in `pyproject.toml` additively (project `dependencies` or `[project.optional-dependencies] media` if RF-01 already introduced that extra — prefer **project dependencies** if RF-01 already moved runtime deps to the main list).

- **Non-Goals:**
  - Changing Pydantic manifest schema versions, validator `ERR_*` codes, or golden JSON fixtures except adding tiny **test-only** synthetic manifests under `tests/fixtures/qa/` if needed.
  - Human-in-the-loop approval UI, uploading artifacts to Instagram, or cloud storage.
  - Modifying **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Full pixel diff / perceptual hashing against golden images (only structural collision rules and file existence).
  - Auto-fixing overlay positions or re-rendering on QA failure.

## 3. Acceptance Criteria

1. **Given** offline test fixtures with a valid preview video (or `tests/conftest.py` ffmpeg-backed stills), compliant manifest/analysis, and **all six** overlay alpha masks present under `{preview_stem}_overlay_mask/{label}.png`, **when** `generate_qa_artifacts` runs, **then** `out_dir/qa_strip.jpg`, `out_dir/qa_ig_mask.jpg`, and `out_dir/qa_report.json` exist, the strip is a readable **3×2** grid with six labels (`hook`, `caption`, `broll_pip`, `info_card`, `cta`, `cover`) rendered via Pillow `ImageDraw` (no ffmpeg `drawtext`), `qa_ig_mask.jpg` is the same **3×2** layout with red dead-zone and green chin overlays on **every** cell, and `qa_report.json` has `"passed": true` with an empty `violations` list. **Given** standalone `reel qa` with masks omitted, **when** rect/chin checks pass, **then** warning `QA_MASK_MISSING` entries may appear but `"passed": true`.
2. **Given** a manifest with an overlay `OverlayRect` placing content at **`y2 > 1480`** (e.g. box spanning `y=1550` in **1080×1920** space, per acceptance synthetic), **when** QA runs, **then** `"passed": false` and at least one violation references the bottom IG UI dead zone with an actionable message (field/label + coordinates).
3. **Given** a manifest with an overlay rect in the bottom-right engagement rail (**`x1 >= 950`, `y1 >= 1200`, `x2=1060`, `y2=1400`** in 1080 space, satisfying `x > 900` and `y >= 900`) **or** a synthetic alpha-mask PNG with pixels ≥ 128 inside the scaled right-rail dead zone (since Pydantic forbids `pip_position="bottom_right"` at parse time), **when** QA runs, **then** `"passed": false` and a violation cites the right-rail dead zone.
4. **Given** `framing_mode == "full_bleed_chin_safe"`, `analysis.face.chin_y_p95` set, a **`speaker`** segment active, and a **non-`flash_card`** overlay with **`y1 < chin_y_p95 + 40`** in the lower half (`y2 >= 900`), **when** QA runs, **then** `"passed": false` and a violation cites the chin safe guideline. **Given** a B-roll segment with `pip_position` set, **when** QA runs, **then** `QA_CHIN` is **not** applied to the PiP rect.
5. **Given** the CLI, **when** `uv run reel qa --video … --manifest … --analysis …` succeeds QA, **then** exit code **0**; **when** QA fails, **then** exit code **1** and Rich prints each violation.
6. **Given** `reel render --mode preview` without `--skip-qa`, **when** preview render completes, **then** six overlay masks are written, QA runs automatically, artifacts land in the preview output directory (`video_path.parent`), and the log line includes the absolute or cwd-relative path to `qa_ig_mask.jpg`.
7. **When** `uv run pytest tests/test_qa.py` and `uv run ruff check .`, **then** both exit **0** on Python 3.12 with `uv sync --group dev` (no network).

### Requirement traceability (Deliverables → implementation → tests)

| RF-05 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| IG dead-zone polygons (1080 + 540 scale) | `qa.py` `IG_DEAD_ZONES_*`, `_scale_rect_to_preview` | Unit test: point inside rail zone detected; scale 0.5 preserves intersection |
| `generate_qa_artifacts` | `qa.py` | Three artifacts + `QaReport`; `passed True` with six masks present; empty violations |
| 6-frame labeled strip | `qa.py` `_sample_frames`, `_build_contact_sheet` | Strip = 3×2 cell grid; labels via `ImageDraw` only |
| `qa_ig_mask.jpg` overlays | `qa.py` `_build_ig_mask_sheet` | Same 3×2 as strip; red dead zones + green chin on all six cells |
| Alpha mask + rect collision | `qa.py` `_check_collisions` | Fail: bottom zone, right rail (rect + mask PNG), chin on speaker overlay; chin skipped for broll PiP |
| Preview mask export | `render.py` preview path | Six `{label}.png` at QA timestamps; preview QA has no `QA_MASK_MISSING` |
| `reel qa` CLI | `cli.py` | Default `out_dir = video_path.parent`; CliRunner exit 0/1 |
| Preview auto-QA | `render.py`, `cli.py` flags | Masks + `generate_qa_artifacts`; log `qa_ig_mask.jpg`; `--skip-qa` skips |
| `qa_report.json` persistence | `generate_qa_artifacts` | JSON round-trip; paths as strings |

## 4. Proposed Implementation Steps

**Protected paths (do not edit):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — Dependencies (`pyproject.toml`)

- Add runtime dependencies required for QA: **`pillow`**, **`numpy`** (and preserve existing **`pydantic`**, **`typer`**, **`rich`** if RF-01 already added them).
- Do **not** rename the console script entrypoint; it remains `reel = "reel_factory.cli:app"`.
- Preserve all existing CLI subcommands (`doctor`, `validate`, `prep`, `analyze`, `broll-prep`, `render`); add `qa` only.

### Step 2 — Constants and geometry (`src/reel_factory/qa.py`)

Define module-level constants aligned with RF-05 and RF-01 validator semantics:

| Constant | Value (1080×1920) |
|----------|-------------------|
| `CANVAS_WIDTH` | `1080` |
| `CANVAS_HEIGHT` | `1920` |
| `PREVIEW_WIDTH` | `540` |
| `PREVIEW_HEIGHT` | `960` |
| `IG_TOP_DEAD_Y` | `250` (exclusive upper band: `y < 250`) |
| `IG_BOTTOM_DEAD_Y` | `1480` (exclusive lower band: `y > 1480`) |
| `IG_LEFT_DEAD_X` | `60` (`x < 60`) |
| `IG_RAIL_DEAD_X` | `900` with `y >= 900` (`x > 900`) |
| `CHIN_BUFFER_PX` | `40` |
| `ALPHA_VIOLATION_THRESHOLD` | `128` |
| `PIP_BOTTOM_LEFT_RECT` | `x1=60, x2=340, y1=1080, y2=1360` |
| `PIP_TOP_LEFT_RECT` | `x1=60, x2=340, y1=260, y2=540` |

Implement helpers (names illustrative; keep pure where possible for unit tests):

- `_scale_y_to_preview(y: int) -> int` / `_scale_rect_to_preview(rect: OverlayRect) -> tuple[int, int, int, int]` using `PREVIEW_WIDTH / CANVAS_WIDTH` and `PREVIEW_HEIGHT / CANVAS_HEIGHT`.
- `_pip_rect_for_segment(segment: TimelineSegment) -> OverlayRect | None` — delegate to `render.get_pip_rect` when exported; else use `PIP_*_RECT` constants above for `pip_position in {"bottom_left", "top_left"}` only.
- `_build_ig_dead_zone_mask(width: int, height: int) -> numpy.ndarray` — boolean or uint8 mask where **True** = forbidden UI pixel.
- `_build_chin_mask(width: int, height: int, chin_y_p95: int | None, framing_mode: str) -> numpy.ndarray | None` — for `full_bleed_chin_safe`, forbidden band is preview-scaled `y < chin_y_p95 + CHIN_BUFFER_PX` intersected with lower half (`y >= 450` at 540×960); otherwise `None`.

**Preserved invariants:** Dead-zone definitions stay consistent with `validator.ERR_SAFE_ZONE` rect rules; QA does **not** loosen validator thresholds.

### Step 3 — Data models (`src/reel_factory/qa.py`)

- `QaViolation`: fields `code: str` (e.g. `QA_IG_TOP`, `QA_IG_BOTTOM`, `QA_IG_LEFT`, `QA_IG_RAIL`, `QA_CHIN`, `QA_PIP_RAIL`, `QA_MASK_MISSING`), `severity: Literal["error", "warning"]`, `message: str`, `details: dict[str, Any]` (optional `frame`, `rect`, `overlay_type`, `pip_segment_index`).
- `QaReport`: `passed: bool`, `violations: list[QaViolation]`, `qa_strip_path: Path`, `qa_ig_mask_path: Path`, `frames: dict[str, float]` (output-timeline seconds sampled).
- `def report_passed(violations: list[QaViolation]) -> bool` — **`passed`** is `True` only when no violation has severity **error** (`QA_MASK_MISSING` is **warning** and does not fail `passed`).

### Step 4 — Frame sampling (`src/reel_factory/qa.py`)

Implement `_qa_frame_timestamps(manifest: ReelManifest, analysis: AnalysisResult, *, cover_path: Path | None) -> dict[str, float]` keyed by:

| Label | Selection rule (output timeline seconds) |
|-------|-------------------------------------------|
| `hook` | `min(1.0, max(0.25, _reel_duration * 0.05))` or start of first segment + `0.25` |
| `caption` | Midpoint on output timeline of first mapped `WordTiming` in `analysis.words` on a `speaker` segment, preferring a token in `manifest.caption_highlights`, else first mapped word, else `min(2.0, _reel_duration * 0.25)` |
| `broll_pip` | Midpoint of first segment in `_output_timeline` with `type in {"broll", "montage_broll"}` and `pip_position != "none"`, else reel midpoint |
| `info_card` | Midpoint of first overlay with `type == "info_card"`, else reel midpoint |
| `cta` | Midpoint of `[cta_start, cta_end]` using `_resolve_cta_start(manifest)` and `_reel_duration(manifest)` |
| `cover` | If `cover_path` is set, timestamp ignored for extraction (load still); else `manifest.cover_frame.timestamp_sec` clamped to `[0, _reel_duration]` |

Export `QA_STRIP_LABELS` (fixed order for strip rows/cols) for reuse by `render.py` mask export.

Use **`ffmpeg`** to extract stills: `ffmpeg -ss {t} -i {video} -frames:v 1 -q:v 2 {tmp.jpg}` at preview resolution (video already 540×960), **30s** subprocess timeout per invocation. For `cover` with `cover_path`, resize/crop to preview size with Pillow.

**Negative cases:** Empty `segments` → `_reel_duration == 0`; sample at `t=0` only and duplicate for missing labels. `ffmpeg` failure → raise `QaRuntimeError` caught by CLI → exit **1** with Rich message (do not write partial report as passed).

### Step 5 — Visual artifacts (`src/reel_factory/qa.py`)

- **`qa_strip.jpg`:** Each cell = extracted frame + bottom text label (white on dark bar) via Pillow **`ImageDraw.text`** only (no ffmpeg `drawtext`). Arrange **`3` columns × `2` rows** in fixed order: row0 `hook`, `caption`, `broll_pip`; row1 `info_card`, `cta`, `cover`. Cell size = preview dimensions; total sheet `1620×1920` if no extra padding (document padding if added).
- **`qa_ig_mask.jpg`:** Duplicate the **3×2** `qa_strip` layout (same six frames). On **each** cell, draw semi-transparent **red** fills over IG dead zones and a **green** horizontal line at scaled `chin_y_p95 + 40` when `framing_mode == "full_bleed_chin_safe"` and `chin_y_p95` is set. Save JPEG quality ~85. Helper `_build_ig_mask_sheet(cell_images: list[PIL.Image], ...) -> PIL.Image` composes the grid.

### Step 6 — Collision detection (`src/reel_factory/qa.py`)

`generate_qa_artifacts(video_path, manifest, analysis, cover_path, out_dir, *, overlay_mask_dir: Path | None = None) -> QaReport`:

1. Ensure `out_dir.mkdir(parents=True, exist_ok=True)`.
2. Resolve `overlay_mask_dir` default: `video_path.with_suffix("")` parent + `{video_path.stem}_overlay_mask/` beside the video (or explicit sibling of preview stem per render convention).
3. Sample frames and build `qa_strip.jpg` and `qa_ig_mask.jpg`.
4. **Rect checks (1080 space, scaled to preview for intersection):**
   - Every `manifest.overlays` item with `rect is not None` — intersection with each dead zone → violation.
   - **PiP rects:** For each timeline segment with `pip_position in {"bottom_left", "top_left"}`, use `_pip_rect_for_segment` (canonical rects above). Compare against dead zones; B-roll PiP is included for **IG rail/bottom/top/left** rect checks only.
5. **Alpha mask checks:** For each QA label, load `overlay_mask_dir / f"{label}.png"` if present; resize to preview; flag pixels where `(mask >= ALPHA_VIOLATION_THRESHOLD) & dead_zone_mask`. On **speaker**-segment frames in `full_bleed_chin_safe` with `chin_mask` not `None`, also flag `(mask >= threshold) & chin_mask`. If file missing, append **warning** `QA_MASK_MISSING` (does not fail `passed`).
6. **Chin rect check:** When `full_bleed_chin_safe` and `chin_y_p95 is not None`, for each **non-`flash_card`** overlay with `rect` whose active window intersects a **`speaker`** segment and `y2 >= 900`, if `y1 < chin_y_p95 + CHIN_BUFFER_PX` → `QA_CHIN`. **Do not** run this rule on PiP rects or broll-only geometry.
7. Set `passed = report_passed(violations)`.
8. Write `out_dir / "qa_report.json"` and return `QaReport`.

**Preserved invariants:** Semantic overlays (`rect is None`) are **skipped** for rect collision (matches validator). Validator may pass while QA fails if rendered pixels encroach beyond manifest rects — intentional (catches render bugs).

**Negative / out-of-order cases:**

- Stale `analysis.face.chin_y_p95` / missing face metrics → skip chin mask and chin rect violations (IG dead zones still apply).
- Unknown overlay types in future schema → ignored by rect iterator if not in `OverlayItem` union (Pydantic parse prevents unknown).
- Re-entrant calls with same `out_dir` → overwrite artifacts idempotently.

### Step 7 — CLI (`src/reel_factory/cli.py`)

Add Typer command **`qa`**:

```
reel qa --video PATH --manifest PATH --analysis PATH [--cover PATH] [--out-dir PATH]
```

- Default **`--out-dir`** to **`video_path.parent`** (canonical preview work dir, e.g. `work/<reel_id>/`, matching RF-06 paths).
- Optional `--overlay-mask-dir` defaulting to `{preview_stem}_overlay_mask/` beside the video.
- Parse JSON via `ReelManifest.model_validate_json`, `AnalysisResult.model_validate_json`.
- Call `generate_qa_artifacts`.
- Print Rich summary table of violations; print **`qa_ig_mask.jpg`** path on its own highlighted line.
- Exit **0** if `report.passed` else **1**.

**Preserved invariants:** Existing `doctor`, `validate`, `prep`, `analyze`, `broll-prep`, and `render` subcommands unchanged in name and exit semantics.

### Step 8 — Render integration (`src/reel_factory/render.py`)

At end of preview render path (function that writes the 540×960 preview MP4):

1. Compute QA frame timestamps via `_qa_frame_timestamps` (import from `qa.py` or shared helper).
2. **Export overlay alpha masks:** For each of the six labels, rasterize composited overlay alpha at that timestamp into `{preview_stem}_overlay_mask/{label}.png` (reuse `cards.py` / renderer helpers or an existing compositor hook — grayscale/alpha **0–255** at preview resolution). Masks must align with collision checks in Step 6.
3. Unless `skip_qa` is **True**, invoke `generate_qa_artifacts` with `out_dir=video_path.parent` and the mask directory above.
4. Wire `skip_qa: bool = typer.Option(False, "--skip-qa", help=...)` on `reel render`.
5. If QA fails, set CLI exit code **1**.
6. Log: `QA IG mask: {qa_ig_mask_path}`.

**Do not** change non-preview render modes.

### Step 9 — Tests (`tests/test_qa.py`)

Use **`pytest`** only (per `pyproject.toml`). No network. Prefer **`tests/conftest.py`** ffmpeg fixtures for real frame extraction where the environment provides `ffmpeg`.

| Test | Purpose |
|------|---------|
| `test_generate_qa_artifacts_passes_compliant_synthetic` | Minimal manifest/analysis, preview video via conftest, **six** neutral/compliant overlay mask PNGs → `passed`, empty `violations`, three artifact files |
| `test_qa_warns_mask_missing_standalone` | Omit mask dir → `QA_MASK_MISSING` warnings, `passed True` if rects clean |
| `test_qa_fails_overlay_bottom_ig_zone` | Overlay rect with `y1=1500, y2=1580` → `QA_IG_BOTTOM` |
| `test_qa_fails_overlay_right_rail` | `OverlayRect(x1=950, y1=1200, x2=1060, y2=1400)` → `QA_IG_RAIL` |
| `test_qa_fails_alpha_mask_right_rail` | Synthetic mask PNG with pixels ≥ 128 in scaled right rail → `QA_IG_RAIL` |
| `test_qa_fails_chin_speaker_overlay` | `full_bleed_chin_safe`, `chin_y_p95=1100`, non-`flash_card` overlay on speaker segment `y1=1080` in lower half → `QA_CHIN` |
| `test_qa_skips_chin_on_broll_pip` | B-roll segment + `bottom_left` PiP → no `QA_CHIN` on PiP rect |
| `test_qa_ig_mask_all_cells` | `qa_ig_mask.jpg` dimensions match 3×2 strip; metadata or pixel probe confirms six composited cells |
| `test_cli_qa_exit_codes` | `CliRunner` mocks `generate_qa_artifacts` returning pass/fail |
| `test_dead_zone_mask_scale` | Pure geometry: 1080 rect maps to preview intersection |

Shared fixtures in `tests/fixtures/qa/` (JSON + small PNG masks). Do not rely on lavfi-only mocks when conftest provides ffmpeg.

### Step 10 — Optional public exports (`src/reel_factory/__init__.py`)

- Optionally re-export `generate_qa_artifacts`, `QaReport`, `QA_STRIP_LABELS` for library callers; **do not** remove existing exports.

## 5. Verification, Risks & Rollback

### Verification

Run from repository root (matches `.agent-factory.yml` `test_command`):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_qa.py -q
uv run pytest -q
```

Optional manual (requires local `ffmpeg`):

```bash
uv run reel qa --video work/<reel_id>/preview.mp4 --manifest examples/reel2_golden_manifest.json --analysis examples/reel2_sample_analysis.json
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **RF-01 / RF-04 not merged** — missing `schema.py`, PiP helper, or preview render | Land RF-05 after RF-04; `depends_on_plan` documents ordering; stub only if unavoidable. |
| **PiP rect drift** vs actual renderer layout | Import `get_pip_rect` from `render.py`; canonical `PIP_*_RECT` constants match RF-04; tests use same helper. |
| **ffmpeg timeout / missing binary** | **30s** per-frame timeout; catch subprocess errors; `reel qa` exit **1**; document `reel doctor` prerequisite. |
| **Mask export mismatch** vs on-screen pixels | Single compositor path in preview render; QA loads same `{label}.png` stems as export. |
| **Auth / secrets** | No credentials; local paths only. |
| **Backward compatibility** | `reel render` without `--skip-qa` gains stricter exit codes — document in CLI help; `--skip-qa` preserves old exit behavior. |
| **False positives from alpha AA** | `ALPHA_VIOLATION_THRESHOLD = 128` tunable constant. |
| **Large preview files / slow QA** | Six frame seeks only; ffmpeg `-ss` before `-i` for speed. |

### Rollback

Revert the RF-05 merge commit. No database or hosted state. Removing `qa.py`, CLI/render hooks, and tests restores prior behavior; preview render works again with `--skip-qa` or without the auto-QA block after revert.