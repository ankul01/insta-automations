---
plan_id: 20261216-030925-rf-05-automated-visual-qa-strip-instagra
status: draft
created_at: 2026-12-16T03:09:25Z
---

> **Human Review Required:** This document is a draft technical plan. Review clarifying questions (recommended defaults), acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-05: Automated Visual QA Strip & Instagram Reels Safe-Zone Collision Detector

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- When a labeled strip slot has no matching manifest signal (e.g. no `info_card` overlay, no PiP b-roll segment, or no `cover_path` / `cover_frame`), should the contact sheet still show six cells using a documented fallback timestamp and label, or omit/relabel the row? *(Recommended default: always emit six cells; use reel midpoint or nearest segment midpoint for missing slots and keep the canonical label so the strip layout stays stable for human review.)*
- On `reel render --mode preview`, if QA reports `passed == False`, should the command mirror `reel qa` and exit **1**, or finish with exit **0** while printing violations? *(Recommended default: exit **1** when QA fails so preview cannot ship with undetected IG dead-zone collisions; honor `--skip-qa` to restore exit **0** for broken local environments.)*
- For alpha-mask collision detection on extracted preview frames (`540×960`), should any pixel with overlay alpha **> 0** inside a dead zone count as a violation, or only pixels above a visibility threshold? *(Recommended default: alpha **≥ 128** on an 8-bit mask to ignore faint anti-aliasing while still catching readable overlays.)*
- Should `reel qa` require an optional `--overlay-mask <path>` (single full-reel grayscale/alpha PNG or multi-frame dir) supplied by `render.py`, or infer mask paths only from a fixed `out_dir` layout next to the preview video? *(Recommended default: fixed layout beside the video — `{preview_stem}_overlay_mask/` with one PNG per QA timestamp filename stem, plus manifest/PiP rect checks even when mask files are missing; missing mask files emit a **warning**-severity violation code but do not fail rect-only checks.)*

### Assumptions

- **Upstream dependency:** RF-01 (or equivalent merged work) provides `src/reel_factory/schema.py` with `ReelManifest`, `AnalysisResult`, `OverlayRect`, `TimelineSegment`, `OverlayItem`, and `FaceMetrics` (`chin_y_p95: float | None`), plus `src/reel_factory/validator.py` output-timeline helpers (`_output_timeline`, `_reel_duration`, `_resolve_cta_start` or their public re-exports). RF-05 imports these models and reuses the same **1080×1920** overlay coordinate space and IG safe-zone semantics already encoded in `ERR_SAFE_ZONE` / `ERR_CHIN_OVERLAP` (top `y < 250`, bottom `y > 1480`, left `x < 60`, right rail `x > 900` with `y >= 900`; chin line at `chin_y_p95 + 40` when `framing_mode == "full_bleed_chin_safe"`).
- **`src/reel_factory/render.py` exists** (from a prior render wave) and `reel render --mode preview` writes at least: preview video at **540×960**, JSON manifest path input unchanged, and overlay mask PNGs under the agreed `{preview_stem}_overlay_mask/` layout. RF-05 only **adds** the preview tail hook and does not reimplement the ffmpeg filter graph.
- **Runtime deps added in `pyproject.toml`:** `pydantic>=2.7` (if not already present from RF-01), `pillow>=10.0`, `numpy>=1.26`, `typer>=0.12`, `rich>=13.7`. Frame extraction uses **`ffmpeg` / `ffprobe` subprocess** (already required by `reel doctor`) with a **5s** `subprocess` timeout per invocation; tests mock `ffmpeg` or write synthetic still images to avoid CI media binaries beyond what RF-01 already mocks.
- **Preview scale:** Internal geometry for rects and dead zones remains **1080×1920**; preview frames are **540×960** (`scale_x = scale_y = 0.5`). Rect tests scale overlay coordinates into preview space before intersection; mask tests rasterize dead zones at preview resolution.
- **QaReport JSON** is written with `model_dump(mode="json")` if implemented as Pydantic models, or an equivalent `dataclasses.asdict` + `json.dumps` with `Path` serialized as strings.

## 2. Scope and Non-Goals

- **In Scope:**
  - New module `src/reel_factory/qa.py` with IG dead-zone constants, mask rasterization, frame sampling, contact-sheet and IG-mask image artifacts, collision engine, and `generate_qa_artifacts(...) -> QaReport`.
  - New types in `qa.py` (or re-exported from `src/reel_factory/__init__.py`): `QaViolation`, `QaReport` with fields matching the requirement (`passed`, `violations`, artifact paths).
  - CLI subcommand `reel qa` in `src/reel_factory/cli.py` and preview integration in `src/reel_factory/render.py` (`--skip-qa`, exit codes, prominent `qa_ig_mask.jpg` path logging).
  - Offline tests in `tests/test_qa.py` covering pass case, three synthetic failure geometries from acceptance criteria, and artifact file presence.
  - Declare any new third-party dependencies in `pyproject.toml` (project `dependencies` or `[project.optional-dependencies] media` if RF-01 already introduced that extra — prefer **project dependencies** if RF-01 already moved runtime deps to the main list).

- **Non-Goals:**
  - Changing Pydantic manifest schema versions, validator `ERR_*` codes, or golden JSON fixtures except adding tiny **test-only** synthetic manifests under `tests/fixtures/qa/` if needed.
  - Human-in-the-loop approval UI, uploading artifacts to Instagram, or cloud storage.
  - Modifying **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Full pixel diff / perceptual hashing against golden images (only structural collision rules and file existence).
  - Auto-fixing overlay positions or re-rendering on QA failure.

## 3. Acceptance Criteria

1. **Given** offline test fixtures that synthesize a valid preview video (or mocked frame stills) and compliant manifest/analysis, **when** `generate_qa_artifacts` runs, **then** `out_dir/qa_strip.jpg`, `out_dir/qa_ig_mask.jpg`, and `out_dir/qa_report.json` exist, the strip is a readable **3×2** grid with six labels (`hook`, `caption`, `broll_pip`, `info_card`, `cta`, `cover`), and `qa_report.json` has `"passed": true` with an empty `violations` list.
2. **Given** a manifest with an overlay `OverlayRect` placing content at **`y2 > 1480`** (e.g. box spanning `y=1550` in **1080×1920** space, per acceptance synthetic), **when** QA runs, **then** `"passed": false` and at least one violation references the bottom IG UI dead zone with an actionable message (field/label + coordinates).
3. **Given** a manifest with a PiP or overlay rect in the bottom-right engagement rail (**`x1 >= 950`, `y1 >= 1200`** in 1080 space, satisfying `x > 900` and `y >= 900`), **when** QA runs, **then** `"passed": false` and a violation cites the right-rail dead zone.
4. **Given** `framing_mode == "full_bleed_chin_safe"`, `analysis.face.chin_y_p95` set, and an overlay with **`y1 < chin_y_p95 + 40`** in the lower half (`y2 >= 900`), **when** QA runs, **then** `"passed": false` and a violation cites the chin safe guideline.
5. **Given** the CLI, **when** `uv run reel qa --video … --manifest … --analysis …` succeeds QA, **then** exit code **0**; **when** QA fails, **then** exit code **1** and Rich prints each violation.
6. **Given** `reel render --mode preview` without `--skip-qa`, **when** preview render completes, **then** QA runs automatically and the log line includes the absolute or cwd-relative path to `qa_ig_mask.jpg`.
7. **When** `uv run pytest tests/test_qa.py` and `uv run ruff check .`, **then** both exit **0** on Python 3.12 with `uv sync --group dev` (no network).

### Requirement traceability (Deliverables → implementation → tests)

| RF-05 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| IG dead-zone polygons (1080 + 540 scale) | `qa.py` `IG_DEAD_ZONES_*`, `_scale_rect_to_preview` | Unit test: point inside rail zone detected; scale 0.5 preserves intersection |
| `generate_qa_artifacts` | `qa.py` | Produces three artifacts + `QaReport`; `passed True` on golden-compliant synthetic |
| 6-frame labeled strip | `qa.py` `_sample_frames`, `_build_contact_sheet` | Strip image dimensions = 3×2 cell grid; six labels present in QA metadata |
| `qa_ig_mask.jpg` overlays | `qa.py` `_draw_ig_mask_overlay` | File exists; red dead zones + green chin line drawn when `chin_y_p95` set |
| Alpha mask + rect collision | `qa.py` `_check_collisions` | Fail cases for bottom zone, right rail, chin (acceptance criteria 2–4) |
| `reel qa` CLI | `cli.py` | CliRunner exit 0/1 |
| Preview auto-QA | `render.py`, `cli.py` flags | Smoke test with mocked `generate_qa_artifacts` called when `--skip-qa` absent |
| `qa_report.json` persistence | `generate_qa_artifacts` | JSON round-trip; paths as strings |

## 4. Proposed Implementation Steps

**Protected paths (do not edit):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — Dependencies (`pyproject.toml`)

- Add runtime dependencies required for QA: **`pillow`**, **`numpy`** (and preserve existing **`pydantic`**, **`typer`**, **`rich`** if RF-01 already added them).
- Do **not** rename the console script entrypoint; it remains `reel = "reel_factory.cli:app"`.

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

Implement helpers (names illustrative; keep pure where possible for unit tests):

- `_scale_y_to_preview(y: int) -> int` / `_scale_rect_to_preview(rect: OverlayRect) -> tuple[int, int, int, int]` using `PREVIEW_WIDTH / CANVAS_WIDTH` and `PREVIEW_HEIGHT / CANVAS_HEIGHT`.
- `_build_ig_dead_zone_mask(width: int, height: int) -> numpy.ndarray` — boolean or uint8 mask where **True** = forbidden UI pixel.
- `_build_chin_mask(height: int, chin_y_p95: int | None, framing_mode: str) -> numpy.ndarray | None` — for `full_bleed_chin_safe`, forbidden band is `y < chin_y_p95 + CHIN_BUFFER_PX` intersected with lower half (`y >= 900` scaled); otherwise `None` (skip chin raster check).

**Preserved invariants:** Dead-zone definitions stay consistent with `validator.ERR_SAFE_ZONE` rect rules; QA does **not** loosen validator thresholds.

### Step 3 — Data models (`src/reel_factory/qa.py`)

- `QaViolation`: fields `code: str` (e.g. `QA_IG_TOP`, `QA_IG_BOTTOM`, `QA_IG_LEFT`, `QA_IG_RAIL`, `QA_CHIN`, `QA_PIP_RAIL`, `QA_MASK_MISSING`), `severity: Literal["error", "warning"]`, `message: str`, `details: dict[str, Any]` (optional `frame`, `rect`, `overlay_type`, `pip_segment_index`).
- `QaReport`: `passed: bool`, `violations: list[QaViolation]`, `qa_strip_path: Path`, `qa_ig_mask_path: Path`, `frames: dict[str, float]` (output-timeline seconds sampled).
- Property or function `def report_passed(violations: list[QaViolation]) -> bool` — **`passed`** is `True` only when no violation with severity **error** (mask-missing may be **warning** per clarifying default).

### Step 4 — Frame sampling (`src/reel_factory/qa.py`)

Implement `_qa_frame_timestamps(manifest: ReelManifest, analysis: AnalysisResult, *, cover_path: Path | None) -> dict[str, float]` keyed by:

| Label | Selection rule (output timeline seconds) |
|-------|-------------------------------------------|
| `hook` | `min(1.0, max(0.25, _reel_duration * 0.05))` or start of first segment + `0.25` |
| `caption` | Midpoint of first `caption_highlights` entry if any, else same as `hook` |
| `broll_pip` | Midpoint of first segment in `_output_timeline` with `type in {"broll", "montage_broll"}` and `pip_position != "none"`, else reel midpoint |
| `info_card` | Midpoint of first overlay with `type == "info_card"`, else reel midpoint |
| `cta` | Midpoint of `[cta_start, cta_end]` using `_resolve_cta_start(manifest)` and `_reel_duration(manifest)` |
| `cover` | If `cover_path` is set, timestamp ignored for extraction (load still); else `manifest.cover_frame.timestamp_sec` clamped to `[0, _reel_duration]` |

Use **`ffmpeg`** to extract stills: `ffmpeg -ss {t} -i {video} -frames:v 1 -q:v 2 {tmp.jpg}` at preview resolution (video already 540×960). For `cover` with `cover_path`, resize/crop to preview size with Pillow.

**Negative cases:** Empty `segments` → `_reel_duration == 0`; sample at `t=0` only and duplicate for missing labels. `ffmpeg` failure → raise `QaRuntimeError` caught by CLI → exit **1** with Rich message (do not write partial report as passed).

### Step 5 — Visual artifacts (`src/reel_factory/qa.py`)

- **`qa_strip.jpg`:** Each cell = frame + bottom text label (white on dark bar). Arrange **`3` columns × `2` rows** in fixed order: row0 `hook`, `caption`, `broll_pip`; row1 `info_card`, `cta`, `cover`. Cell size = preview dimensions; total sheet `1620×1920` if no extra padding (document padding if added).
- **`qa_ig_mask.jpg`:** Start from the **`hook`** frame (or first available). Draw semi-transparent **red** fills over dead zones and a **green** horizontal line at scaled `chin_y_p95 + 40` when applicable. Save JPEG quality ~85.

### Step 6 — Collision detection (`src/reel_factory/qa.py`)

`generate_qa_artifacts(video_path, manifest, analysis, cover_path, out_dir) -> QaReport`:

1. Ensure `out_dir.mkdir(parents=True, exist_ok=True)`.
2. Sample frames and build strip + mask images.
3. **Rect checks (1080 space, scaled to preview for intersection):**
   - Every `manifest.overlays` item with `rect is not None` — intersection with each dead zone → violation.
   - **PiP rects:** For each timeline segment with `pip_position in {"bottom_left", "top_left"}`, compute a fixed PiP rectangle in 1080 space (document constants in `qa.py`, e.g. bottom-left `x1=60, y2=1920, width=360, height=480` adjusted to match render engine if `render.py` exports `PIP_RECTS`; if render exposes `get_pip_rect(segment) -> OverlayRect`, **import and reuse** — do not duplicate divergent geometry). Compare against dead zones using the same intersection helper.
4. **Alpha mask checks:** For each sampled timestamp, load `{video_stem}_overlay_mask/{label}.png` if present; resize to preview; violations where `(mask >= ALPHA_VIOLATION_THRESHOLD) & dead_zone_mask` has any pixel. If file missing, append **warning** `QA_MASK_MISSING` (does not fail `passed` per recommended default).
5. **Chin check:** When `framing_mode == "full_bleed_chin_safe"` and `analysis.face.chin_y_p95 is not None`, for overlays with `rect` and `y2 >= 900`, if `y1 < chin_y_p95 + CHIN_BUFFER_PX` → `QA_CHIN`. Apply same rule to PiP rects touching lower half.
6. Set `passed = len([v for v in violations if v.severity == "error"]) == 0` (add `severity` field on `QaViolation`).
7. Write `out_dir / "qa_report.json"` and return `QaReport`.

**Preserved invariants:** Semantic overlays (`rect is None`) are **skipped** for rect collision (matches validator). Validator may pass while QA fails if rendered pixels encroach beyond manifest rects — intentional (catches render bugs).

**Negative / out-of-order cases:**

- Stale `analysis.face.chin_y_p95` / missing face metrics → skip chin violations (no false pass on rects in chin band if rects explicit).
- Unknown overlay types in future schema → ignored by rect iterator if not in `OverlayItem` union (Pydantic parse prevents unknown).
- Re-entrant calls with same `out_dir` → overwrite artifacts idempotently.

### Step 7 — CLI (`src/reel_factory/cli.py`)

Add Typer command **`qa`**:

```
reel qa --video PATH --manifest PATH --analysis PATH [--cover PATH] [--out-dir PATH]
```

- Default `--out-dir` to `video_path.parent / "qa"` or alongside video as `{stem}_qa/` (pick one; **recommended:** `{video_path.with_suffix('')}_qa/`).
- Parse JSON via `ReelManifest.model_validate_json`, `AnalysisResult.model_validate_json`.
- Call `generate_qa_artifacts`.
- Print Rich summary table of violations; print **`qa_ig_mask.jpg`** path on its own highlighted line.
- Exit **0** if `report.passed` else **1**.

**Preserved invariants:** Existing `doctor` and `validate` subcommands unchanged in name and exit semantics.

### Step 8 — Render integration (`src/reel_factory/render.py`)

At end of preview render path (function that writes the 540×960 preview MP4):

- Unless `skip_qa` flag is **True**, invoke `generate_qa_artifacts` with paths used during render, writing into the preview output directory.
- Wire `skip_qa: bool = typer.Option(False, "--skip-qa", help=...)` on `reel render`.
- If QA fails, set CLI exit code **1** (per recommended default).
- Log: `QA IG mask: {qa_ig_mask_path}`.

**Do not** change non-preview render modes.

### Step 9 — Tests (`tests/test_qa.py`)

Use **`pytest`** only (per `pyproject.toml`). No network.

| Test | Purpose |
|------|---------|
| `test_generate_qa_artifacts_passes_compliant_synthetic` | Build minimal manifest/analysis, synthetic 540×960 video (ffmpeg lavfi **or** solid-color PNG sequence fixture), empty/neutral overlay masks → `passed`, files exist |
| `test_qa_fails_overlay_bottom_ig_zone` | Overlay rect with `y1=1500, y2=1580` → `QA_IG_BOTTOM` |
| `test_qa_fails_pip_right_rail` | PiP or overlay at `x1=950, y1=1200, x2=1060, y2=1400` → `QA_IG_RAIL` |
| `test_qa_fails_chin_full_bleed` | `full_bleed_chin_safe`, `chin_y_p95=1100`, overlay `y1=1080` in lower half → `QA_CHIN` |
| `test_cli_qa_exit_codes` | `CliRunner` mocks `generate_qa_artifacts` returning pass/fail |
| `test_dead_zone_mask_scale` | Pure geometry: 1080 rect maps to preview intersection |

Shared fixtures in `tests/fixtures/qa/` (JSON + small PNG) as needed. Mock `subprocess` for ffmpeg if lavfi unavailable on CI.

### Step 10 — Optional public exports (`src/reel_factory/__init__.py`)

- Optionally re-export `generate_qa_artifacts`, `QaReport` for library callers; **do not** remove existing exports.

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
uv run reel qa --video Export/preview.mp4 --manifest examples/reel2_golden_manifest.json --analysis examples/reel2_sample_analysis.json
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **RF-01 / render not merged** — missing `schema.py` or `render.py` | Land RF-05 only after scaffold + preview render exist, or stub minimal `render.preview_render` in the same PR with clearly scoped lines; plan assumes both files present. |
| **PiP rect drift** vs actual ffmpeg layout | Import PiP rectangle helper from `render.py` if defined; single source of truth; test uses same helper. |
| **ffmpeg timeout / missing binary** | Catch subprocess errors; `reel qa` exit **1** with message; document `reel doctor` prerequisite. |
| **Auth / secrets** | No credentials; local paths only. |
| **Backward compatibility** | `reel render` without `--skip-qa` gains stricter exit codes — document in CLI help; default preserves safety. |
| **False positives from alpha AA** | `ALPHA_VIOLATION_THRESHOLD = 128` tunable constant. |
| **Large preview files / slow QA** | Six frame seeks only; ffmpeg `-ss` before `-i` for speed. |

### Rollback

Revert the RF-05 merge commit. No database or hosted state. Removing `qa.py`, CLI/render hooks, and tests restores prior behavior; preview render works again with `--skip-qa` or without the auto-QA block after revert.