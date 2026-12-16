---
plan_id: 20261216-025015-python-package-scaffold-reelmanifest-v3
status: draft
created_at: 2026-12-16T02:50:15Z
---

# RF-01: Python Package Scaffold, ReelManifest v3.0 Schema & Guardrail Validator

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- How should `ERR_OUTRO_SPLIT` bound the “entire CTA window” when `CtaSpec` only defines `handle`, `tagline`, and `fade_in_sec`? *(Recommended default: treat the CTA window as `[cta_visible_start_sec, reel_end_sec]` where `cta_visible_start_sec` comes from the `start` field of the last overlay with `type == "cta"`, or if none exists, `reel_end_sec - 3.0` seconds.)*
- When `reel validate` is run without `--broll-index` but the manifest contains `broll` or `montage_broll` segments, should validation fail fast or skip broll-specific rules? *(Recommended default: fail with a single `ValidationIssue` code `ERR_MISSING_BROLL_INDEX`, severity `error`, before other broll rules.)*
- Should `reel validate` exit code `0` when issues exist only at severity `warning`? *(Recommended default: yes — exit `1` only if at least one issue has `severity == "error"`.)*
- For overlays that use semantic placement (no explicit pixel `rect`), should Wave-1 guardrails apply safe-zone and clutter checks? *(Recommended default: no — only overlays with an explicit `rect` participate in `ERR_SAFE_ZONE`, `ERR_CHIN_OVERLAP`, and `ERR_CLUTTER_CAP`; semantic overlays are schema-validated only.)*

### Assumptions

- Build backend is **Hatchling** with a **src layout** (`src/reel_factory/`), which is the usual `uv init` / greenfield pattern; `[build-system]` will be added because the current `pyproject.toml` has no build backend yet.
- Project distribution name becomes `reel-factory` (PyPI-normalized) while the import package remains `reel_factory`; version may stay `0.1.0` unless the implementer bumps it for clarity.
- Overlay pixel space is **1080×1920**; `rect` uses integer **`x1`, `y1`, `x2`, `y2`** with **`y1` = top**, **`y2` = bottom**, **`x1` = left**, **`x2` = right** (inclusive edges for intersection tests).
- All v3.0 Pydantic models use **`model_config = ConfigDict(extra="forbid")`** and field validators for word-count limits (`hook_badge_text` ≤ 5 words, `flash_card` text ≤ 6 words).
- `uv sync --group dev` (as in `.github/workflows/ci.yml` and `.github/workflows/ci-main.yml`) installs **project runtime dependencies** (`pydantic`, `typer`, `rich`) plus the **dev** group (`pytest`, `ruff`); no workflow edits are required for dependency install.
- `reel doctor` / `reel validate` CLI tests use **`typer.testing.CliRunner`** with **`unittest.mock.patch`** on `shutil.which` (and optionally `platform.python_version`) so CI stays offline and does not require `ffmpeg` on the runner.
- Existing `tests/test_smoke.py` is **replaced** by the new test modules (no parallel smoke-only test).

## 2. Scope and Non-Goals

- **In Scope:**
  - Replace bootstrap `pyproject.toml` (`name = "app"`) with a `reel-factory` project: Python `>=3.12,<3.13`, runtime deps `pydantic>=2.7`, `typer>=0.12`, `rich>=13.7`, dev deps unchanged (`pytest>=8.0`, `ruff>=0.6`), optional extras `[project.optional-dependencies]` groups **`mac`** (empty placeholder comment for future `mlx-whisper`) and **`media`** (empty placeholder for Phase 2–4), console script **`reel = "reel_factory.cli:app"`**.
  - Workspace directories with `.gitkeep` and `.gitignore` rules exactly as specified in RF-01.
  - `src/reel_factory/schema.py` — all listed models, nested timeline/overlay types, and `build_dynamic_manifest_schema(broll_index: BrollIndex) -> dict`.
  - `src/reel_factory/validator.py` — `ValidationIssue`, `validate_manifest(...)`, and all `ERR_*` rules listed in RF-01 plus `ERR_MISSING_BROLL_INDEX` per clarifying default.
  - `src/reel_factory/cli.py` — `reel doctor`, `reel validate`.
  - `examples/reel2_golden_manifest.json` and `examples/reel2_sample_analysis.json` (and a committed **`examples/reel2_broll_index.json`** fixture used by golden validate tests and CLI examples).
  - `tests/` with **≥ 15** offline unit tests covering schema, dynamic JSON Schema, every validator rule, golden manifest, and CLI exit codes.
  - Minimal `src/reel_factory/__init__.py` (e.g. `__version__` re-export optional).

- **Non-Goals:**
  - Video rendering, ffmpeg filter graphs, transcription, face detection, or broll indexing implementations.
  - Optional dependency installation (`[mac]`, `[media]`) beyond declaring empty extras in `pyproject.toml`.
  - Changes to **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Node.js, HyperFrames, external LLM APIs, or network calls in tests/install.

## 3. Acceptance Criteria

1. **Given** a clean checkout on Python 3.12, **when** `uv sync --group dev` then `uv run pytest`, **then** all tests pass (≥ 15 collected tests) with no network access.
2. **Given** the same environment, **when** `uv run ruff check .`, **then** exit code is 0 with no diagnostics.
3. **Given** `examples/reel2_golden_manifest.json`, `examples/reel2_sample_analysis.json`, and `examples/reel2_broll_index.json`, **when** `uv run reel validate --manifest … --analysis … --broll-index …`, **then** exit code is **0** and Rich output shows **zero** issues with severity `error`.
4. **Given** golden fixtures loaded in process, **when** `validate_manifest(...)` is called, **then** it returns an empty list or only warnings (zero errors).
5. **Given** each `ERR_*` rule, **when** a minimal invalid manifest/analysis/index fixture is validated, **then** at least one `ValidationIssue` with the expected `code` and `severity == "error"` is returned; **when** a corrected fixture is validated, **then** that code is absent.
6. **Given** `build_dynamic_manifest_schema(broll_index)`, **when** the returned dict is inspected, **then** every JSON Schema occurrence of `broll_clip_id` is constrained to an `enum` equal to `sorted(broll_index.clips.keys())` (order may match implementation but must be complete).
7. **Given** `CliRunner` invoking `reel doctor` with mocked Python 3.12 and mocked `ffmpeg`/`ffprobe` on PATH, **when** the command runs, **then** exit code is **0**; **when** `ffprobe` is missing, **then** exit code is **non-zero**.
8. **Given** `CliRunner` invoking `reel validate` with a manifest containing errors, **when** the command runs, **then** exit code is **1**; with only warnings, exit code is **0**.

### Requirement traceability (Deliverables → tests)

| RF-01 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| Pydantic v3.0 models | `schema.py` | Model round-trip JSON, forbid extras, word limits, invalid `framing_mode` |
| Dynamic `broll_clip_id` schema | `build_dynamic_manifest_schema` | Enum keys match index; unknown id fails Pydantic when validated against dynamic schema |
| `ERR_SAFE_ZONE` | `validator.py` | Rect crossing 250/1480/60/900 lower-half rule |
| `ERR_CHIN_OVERLAP` | `validator.py` | `full_bleed_chin_safe` + `chin_y_p95` + overlay `y1` |
| `ERR_CLUTTER_CAP` | `validator.py` | Three overlapping non-caption overlays at one timestamp |
| `ERR_SPEAKER_ANCHOR` | `validator.py` | Speaker runtime &lt; 55% fails; ≥ 55% passes |
| `ERR_CONSECUTIVE_BROLL` | `validator.py` | Two `broll` segments without ≥ 1.2s `speaker` between |
| `ERR_TRIM_BOUNDS` | `validator.py` | Negative start, `end <= start`, end beyond source + tolerance |
| `ERR_UNKNOWN_BROLL` | `validator.py` | Missing clip id in index |
| `ERR_REWIND_BUDGET` | `validator.py` | Fourth rewind; rewind overlapping `analysis.words` |
| `ERR_FLASH_WORD_COUNT` | `validator.py` | Seven-word flash card |
| `ERR_OUTRO_SPLIT` | `validator.py` | Final segment not `speaker` / missing `is_final_outro` / CTA window exceeds final segment |
| Golden examples | `examples/*` | Full validate passes |
| `reel doctor` | `cli.py` | Exit 0 / non-zero with mocks |
| `reel validate` | `cli.py` | Exit 0 / 1 with fixture paths |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — `pyproject.toml` (additive replacement of bootstrap metadata)

| Order | Action |
|------|--------|
| 1.1 | Set `name = "reel-factory"`, `description` to RF-01 purpose, `requires-python = ">=3.12,<3.13"`. |
| 1.2 | Add `dependencies = ["pydantic>=2.7", "typer>=0.12", "rich>=13.7"]`. |
| 1.3 | Keep `[dependency-groups] dev` as today (`pytest>=8.0`, `ruff>=0.6.0`). |
| 1.4 | Add `[project.optional-dependencies] mac = []` and `media = []` (optional single-line comments inside `pyproject` are fine documenting future packages). |
| 1.5 | Add `[project.scripts] reel = "reel_factory.cli:app"`. |
| 1.6 | Add `[build-system]` with `hatchling` and `[tool.hatch.build.targets.wheel] packages = ["src/reel_factory"]` (or equivalent hatch src-layout config). |
| 1.7 | Preserve existing `[tool.ruff]` and `[tool.pytest.ini_options]` blocks unchanged except if `line-length` or `testpaths` already correct. |

**Invariant:** `.agent-factory.yml` `test_command` remains valid: `uv run ruff check . && uv run pytest -q`.

### Step 2 — Workspace layout & `.gitignore`

| Order | Action |
|------|--------|
| 2.1 | Create tracked empty dirs: `Raw/`, `Broll/`, `Style/`, `Export/`, `assets/sfx/`, `assets/fonts/` each with `.gitkeep`. |
| 2.2 | Append `.gitignore` entries: `.venv/`, `.cache/`, `work/`, `Raw/*.mp4`, `Raw/*.mov`, `Raw/*.MOV`, `Broll/*.mp4`, `Broll/*.mov`, `Broll/*.MOV`, `Export/*.mp4`, `Export/*.jpg`, `Export/*.srt`, `Export/*.txt`, `__pycache__/`, `.pytest_cache/`. |

### Step 3 — `src/reel_factory/schema.py`

Define models with **`Literal["3.0"]`** on `schema_version` for `AnalysisResult`, `BrollIndex`, and `ReelManifest`.

**Core timing / analysis models (exact fields per RF-01):**

- `WordTiming`, `PauseWindow`, `FaceMetrics`, `SourceClipInfo`, `AnalysisResult`
- `BrollClipMeta`, `BrollIndex`

**Timeline:**

- `TimelineSegment` with fields: `type: Literal["speaker", "broll", "montage_broll"]`, optional `source_path: str | None`, optional `broll_clip_id: str | None`, `start: float`, `end: float`, `j_cut_lead_sec: float = 0.0`, `pip_position: Literal["none", "bottom_left", "top_left"] = "none"`, `micro_zoom: bool = False`, `is_final_outro: bool = False`.
- `@model_validator(mode="after")` on `TimelineSegment`: enforce mutual exclusivity — `speaker` requires `source_path`; `broll` / `montage_broll` require `broll_clip_id`; `pip_position` only allowed on `speaker` segments (else validation error at parse time).

**Overlays:**

- `OverlayRect(x1, y1, x2, y2: int)`
- `OverlayItem` discriminated by `type: Literal["flash_card", "info_card", "cta"]`:
  - Common: `start: float`, `end: float`, optional `rect: OverlayRect | None`
  - `flash_card`: `text: str` (≤ 6 words via validator)
  - `info_card`: `title: str`, `bullets: list[TimedBullet]` where `TimedBullet(text: str, start: float, end: float)`
  - `cta`: `handle: str`, `tagline: str` (may mirror top-level `CtaSpec` for overlay timing; keep consistent in golden example)

**Other manifest types:**

- `RewindCue(at_sec, duration_sec, sfx: Literal["whoosh"])`
- `SfxCue(at_sec, kind: Literal["whoosh", "pop"], gain_db: float = -16.0)`
- `CtaSpec(handle, tagline, fade_in_sec: float = 0.2)` — add **`visible_start_sec: float`** on the model to support `ERR_OUTRO_SPLIT` per recommended default (documented in model docstring).
- `CoverSpec(source_path, timestamp_sec, title)`
- `ReelManifest` aggregating all RF-01 fields including `segments`, `overlays`, `caption_highlights`, `rewinds`, `sfx_cues`, `cta`, `cover_frame`, plus `framing_mode`, `top_header_text`, `hook_badge_text` (≤ 5 words).

**`build_dynamic_manifest_schema(broll_index: BrollIndex) -> dict`:**

1. Start from `ReelManifest.model_json_schema(mode="validation")`.
2. Deep-walk schema definitions; wherever a property is named `broll_clip_id`, set `"enum": list(broll_index.clips.keys())` (non-empty list; if index empty, use `["__no_clips__"]` only for schema generation tests, not production manifests).
3. Return the mutated dict (do not mutate cached class-level schema in place across calls — copy first).

**Preserved invariants:** JSON field names remain snake_case; `schema_version` must be exactly `"3.0"` for the three root documents.

### Step 4 — `src/reel_factory/validator.py`

**`ValidationIssue`:** `code: str`, `severity: Literal["error", "warning"]`, `message: str`, `field: str | None`.

**`validate_manifest(manifest, analysis, broll_index) -> list[ValidationIssue]`** — deterministic, no I/O, no side effects. Suggested helper functions: `_segment_source_duration(segment, analysis, broll_index) -> float`, `_reel_duration(manifest) -> float`, `_overlays_active_at(t) -> list[OverlayItem]`.

| Code | Rule |
|------|------|
| `ERR_MISSING_BROLL_INDEX` | If any segment type is `broll` or `montage_broll` and `broll_index` is empty/missing clips dict when caller passes empty index — used only from CLI when `--broll-index` omitted (in-process tests always pass index). *CLI layer:* if `--broll-index` not provided and manifest JSON contains any `broll`/`montage_broll` segment, emit this error and skip file load for index. |
| `ERR_SAFE_ZONE` | For each overlay with `rect`, enforce `y1 >= 250`, `y2 <= 1480`, `x1 >= 60`, and if `y2 >= 900` then `x2 <= 900`. |
| `ERR_CHIN_OVERLAP` | If `manifest.framing_mode == "full_bleed_chin_safe"` and `analysis.face.chin_y_p95 is not None`, for lower-half overlays (`y2 >= 900`) with `rect`, require `y1 >= chin_y_p95 + 40`. |
| `ERR_CLUTTER_CAP` | Sample union of all overlay `start`/`end` boundaries (plus manifest end); at any sample timestamp, count active overlays with `type in {"flash_card","info_card","cta"}` and explicit or any overlay per default — **active overlays with `type != caption`** (caption overlays do not exist as a type; do not count `caption_highlights`); if count &gt; 2, error. |
| `ERR_SPEAKER_ANCHOR` | Let `total = _reel_duration`. Sum `(end - start)` for segments where `type == "speaker"`. If `speaker_runtime / total < 0.55` (use `total > 0` guard), error. `montage_broll` does not count as speaker; `broll` does not count as speaker. |
| `ERR_CONSECUTIVE_BROLL` | Walk segments in order; when two adjacent segments both have `type == "broll"` without a `speaker` segment of duration ≥ 1.2s between them, error. `montage_broll` breaks the chain (not counted as `broll` for this rule). |
| `ERR_TRIM_BOUNDS` | For each segment, `start >= -0.05`, `end > start`, `end <= source_duration + 0.05`. `source_duration` from `analysis.primary_clip.duration` for `speaker` (and `source_path` matching primary clip path optional warning only in Wave 1), else from `broll_index.clips[broll_clip_id].duration`. |
| `ERR_UNKNOWN_BROLL` | Any `broll_clip_id` not in `broll_index.clips`. |
| `ERR_REWIND_BUDGET` | If `len(manifest.rewinds) > 3`, error. For each rewind window `[at_sec, at_sec + duration_sec]`, if any `WordTiming` in `analysis.words` overlaps interval (standard overlap: `word.start < rewind_end and word.end > rewind_start`), error. |
| `ERR_FLASH_WORD_COUNT` | Pydantic should catch at parse time; validator double-checks overlay `flash_card` word count &gt; 6 for defense in depth. |
| `ERR_OUTRO_SPLIT` | Final segment in `manifest.segments` must be `type == "speaker"`, `is_final_outro is True`. Compute `cta_start = manifest.cta.visible_start_sec` (or last `cta` overlay `start`, per default). `cta_end = _reel_duration`. Require `cta_start >= final.start` and `cta_end <= final.end` (with 0.05s tolerance). |

**Negative / out-of-order cases:**

- Missing `chin_y_p95`: skip `ERR_CHIN_OVERLAP` (no error).
- Empty `words` list: rewind overlap check still runs; speaker anchor still runs.
- Duplicate validation calls: same inputs → same ordered issue list (sort by `code`, then `field` for stable CLI output).
- Unknown `schema_version` in JSON: **Pydantic parse error** in CLI before `validate_manifest` (exit non-zero via unhandled exception → implementer should catch `ValidationError` and print Rich error, exit 1).

### Step 5 — `src/reel_factory/cli.py`

- `app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)`
- **`doctor` command:** Print Python version (require `3.12.x`), `shutil.which("ffmpeg")`, `shutil.which("ffprobe")`; if `ffmpeg -filters` available (optional subprocess with timeout 5s), grep for `drawtext` — **informational warning** if absent, not a failure. Verify workspace dirs exist (`Raw`, `Broll`, `Style`, `Export`, `assets/sfx`, `assets/fonts`) relative to **current working directory** (not package install path). Exit **0** iff Python 3.12 and both `ffmpeg` and `ffprobe` found; else exit **1**.
- **`validate` command:** Options `--manifest`, `--analysis`, optional `--broll-index` (all `Path`). Load JSON with `path.read_text()`, parse into models, call `validate_manifest`. Print Rich table: Code, Severity, Field, Message. Exit **0** if no errors; **1** if any error.

**Preserved invariants:** CLI subcommand names `doctor` and `validate`; entrypoint name `reel`.

### Step 6 — Examples (`examples/`)

- **`reel2_sample_analysis.json`:** `schema_version "3.0"`, ~30s `primary_clip`, Hindi-relevant placeholder metadata in `reel_id`, realistic `words` list (~30s span), `face.chin_y_p95` set for chin tests, `safe_y_min` per IG rules.
- **`reel2_broll_index.json`:** At least **3** clips keyed by ids referenced in the golden manifest (screen-free swap b-roll), each with `duration`, `keywords`, `best_start`/`best_end`, `cover_score`.
- **`reel2_golden_manifest.json`:** 30s parenting talking-head structure: `framing_mode` chosen for safe overlays, **3** screen-free swap segments, one **`montage_broll`**, speaker anchor ≥ 55%, overlays within safe zones, ≤ 3 rewinds clearing word overlap, flash cards ≤ 6 words, final **`speaker`** + `is_final_outro: true` spanning CTA window, `pip_position` only `none` or allowed corners on speaker segments.

### Step 7 — Tests (`tests/`)

Remove or replace `tests/test_smoke.py` with:

| File | Cases (minimum) |
|------|-----------------|
| `test_schema.py` | ReelManifest golden parse; extra keys forbidden; `hook_badge` 6-word reject; dynamic schema enum contains all broll keys |
| `test_validator.py` | One fail + one pass (where applicable) per `ERR_*`; golden zero errors |
| `test_cli.py` | `doctor` success/fail PATH; `validate` exit codes; optional golden subprocess via `CliRunner` |

Use **`pytest`** only (already in dev group); no `pytest-cov` required.

## 5. Verification, Risks & Rollback

### Verification

Run from repository root (matches `.agent-factory.yml` and CI):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest -q
uv run reel validate \
  --manifest examples/reel2_golden_manifest.json \
  --analysis examples/reel2_sample_analysis.json \
  --broll-index examples/reel2_broll_index.json
```

Optional local manual check (requires ffmpeg installed on machine): `uv run reel doctor`.

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **Auth / secrets** | No credentials in RF-01; examples use fictional paths only. |
| **CI drift** | Do not edit protected workflows; rely on existing `uv sync --group dev` + pytest/ruff jobs. |
| **Schema migration** | Greenfield `3.0`; no backward compatibility with prior manifests. |
| **Float tolerance** | Central constant `TRIM_TOLERANCE_SEC = 0.05` shared by trim and outro checks. |
| **External timeouts** | `doctor` subprocess for `ffmpeg -filters` uses **5s timeout**; failure treated as “drawtext unknown”, not crash. |
| **False-safe-zone on semantic overlays** | Per default, skip rect rules when `rect is None`. |
| **Golden manifest drift** | Single committed golden triplet validated in both unit tests and CLI test. |

### Rollback

Revert the implementation PR on `main` (or avoid merging). No database or hosted state; removing `src/reel_factory/` and restoring bootstrap `pyproject.toml` returns the repo to the pre-RF-01 smoke-test state. No downtime.