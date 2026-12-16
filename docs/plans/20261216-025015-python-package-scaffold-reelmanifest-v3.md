---
plan_id: 20261216-025015-python-package-scaffold-reelmanifest-v3
status: draft
created_at: 2026-12-16T02:50:15Z
revised_at: 2026-12-16T03:07:00Z
---

> **Human Review Required:** This document is a draft technical plan. Review assumptions, acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-01: Python Package Scaffold, ReelManifest v3.0 Schema & Guardrail Validator

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- Build backend is **Hatchling** with a **src layout** (`src/reel_factory/`), which is the usual `uv init` / greenfield pattern; `[build-system]` will be added because the current `pyproject.toml` has no build backend yet.
- Project distribution name becomes `reel-factory` (PyPI-normalized) while the import package remains `reel_factory`; version may stay `0.1.0` unless the implementer bumps it for clarity.
- Overlay pixel space is **1080×1920**; `rect` uses integer **`x1`, `y1`, `x2`, `y2`** with **`y1` = top**, **`y2` = bottom**, **`x1` = left**, **`x2` = right** (inclusive edges for intersection tests). **`OverlayRect`** enforces **`0 <= x1 < x2 <= 1080`** and **`0 <= y1 < y2 <= 1920`** at parse time.
- **`TimelineSegment.start` / `end`** are **source-clip trim timestamps** (seconds into the speaker primary clip or the indexed b-roll clip). **Overlays**, **rewinds**, **`SfxCue.at_sec`**, and **`_reel_duration(manifest)`** use the **output (reel) timeline**: segment *i* has output window **`[out_start_i, out_end_i]`** with **`out_duration_i = end_i - start_i`** (Wave 1 does not shorten output duration for `j_cut_lead_sec`; that field is stored for later render phases). Windows are computed by walking `manifest.segments` in order and cumulating **`out_start`** / **`out_end`**.
- Talking-head **PiP** appears on **b-roll cutaways**, not full-screen speaker shots: **`pip_position`** (`none` | `bottom_left` | `top_left`) is meaningful on **`broll`** and **`montage_broll`** segments; **`speaker`** segments must have **`pip_position == "none"`** (enforced at Pydantic parse time).
- All v3.0 Pydantic models use **`model_config = ConfigDict(extra="forbid")`** and a field validator for **`hook_badge_text` ≤ 5 words**. **`flash_card`** word count is **not** enforced at parse time; **`validate_manifest()`** emits **`ERR_FLASH_WORD_COUNT`** so invalid flash text appears in the same Rich table as other guardrails and tests can build over-limit manifests without parse failures.
- **Clarification resolutions (human `/revise`):**
  - **`ERR_OUTRO_SPLIT`:** CTA visibility window on the **output timeline** is **`[cta_start, cta_end]`** with **`cta_end = _reel_duration(manifest)`** and **`cta_start = manifest.cta.visible_start_sec`** if set, else the **`start`** of the last overlay with **`type == "cta"`**, else **`cta_end - 3.0`**. The window must lie within the **final segment’s output window** (not its source trim fields): **`cta_start >= final_out_start - TRIM_TOLERANCE_SEC`** and **`cta_end <= final_out_end + TRIM_TOLERANCE_SEC`**.
  - **`ERR_MISSING_BROLL_INDEX`:** When **`validate_manifest(..., broll_index=None)`** and the manifest contains any **`broll`** / **`montage_broll`** segment, emit **`ERR_MISSING_BROLL_INDEX`** (severity **`error`**) and **skip broll-index-dependent rules** (`ERR_UNKNOWN_BROLL`, b-roll **`ERR_TRIM_BOUNDS`**, etc.). CLI passes **`None`** when **`--broll-index`** is omitted (no raw-JSON segment sniffing in **`cli.py`**).
  - **`reel validate` exit codes:** Exit **`0`** when issues exist only at severity **`warning`**; exit **`1`** only if at least one issue has **`severity == "error"`**.
  - **Semantic overlays (`rect is None`):** Participate in **`ERR_CLUTTER_CAP`** (count toward the cap). **Do not** participate in **`ERR_SAFE_ZONE`** or **`ERR_CHIN_OVERLAP`** (rect-required rules only).
- `uv sync --group dev` (as in `.github/workflows/ci.yml` and `.github/workflows/ci-main.yml`) installs **project runtime dependencies** (`pydantic`, `typer`, `rich`) plus the **dev** group (`pytest`, `ruff`); no workflow edits are required for dependency install.
- `reel doctor` / `reel validate` CLI tests use **`typer.testing.CliRunner`** with **`unittest.mock.patch`** on `shutil.which` (and optionally `platform.python_version`) so CI stays offline and does not require `ffmpeg` on the runner.
- Existing `tests/test_smoke.py` is **replaced** by the new test modules (no parallel smoke-only test).

## 2. Scope and Non-Goals

- **In Scope:**
  - Replace bootstrap `pyproject.toml` (`name = "app"`) with a `reel-factory` project: Python `>=3.12,<3.13`, runtime deps `pydantic>=2.7`, `typer>=0.12`, `rich>=13.7`, dev deps unchanged (`pytest>=8.0`, `ruff>=0.6`), optional extras `[project.optional-dependencies]` groups **`mac`** (empty placeholder comment for future `mlx-whisper`) and **`media`** (empty placeholder for Phase 2–4), console script **`reel = "reel_factory.cli:app"`**.
  - Workspace directories with `.gitkeep` and `.gitignore` rules exactly as specified in RF-01 (recursive media globs per polish item).
  - `src/reel_factory/schema.py` — all listed models, nested timeline/overlay types, and `build_dynamic_manifest_schema(broll_index: BrollIndex) -> dict` with **`null`** preserved on optional **`broll_clip_id`**.
  - `src/reel_factory/validator.py` — `ValidationIssue`, `validate_manifest(..., broll_index: BrollIndex | None = None)`, output-timeline helpers, and all **`ERR_*`** rules listed in RF-01 including **`ERR_MISSING_BROLL_INDEX`** inside **`validate_manifest()`**.
  - `src/reel_factory/cli.py` — `reel doctor`, `reel validate`.
  - `examples/reel2_golden_manifest.json` and `examples/reel2_sample_analysis.json` (and a committed **`examples/reel2_broll_index.json`** fixture used by golden validate tests and CLI examples).
  - `tests/` with **≥ 15** offline unit tests covering schema, dynamic JSON Schema **dict structure**, every validator rule, golden manifest, and CLI exit codes.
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
4. **Given** golden fixtures loaded in process, **when** `validate_manifest(...)` is called with a parsed **`BrollIndex`**, **then** it returns an empty list or only warnings (zero errors).
5. **Given** each `ERR_*` rule, **when** a minimal invalid manifest/analysis/index fixture is validated, **then** at least one `ValidationIssue` with the expected `code` and `severity == "error"` is returned; **when** a corrected fixture is validated, **then** that code is absent.
6. **Given** `build_dynamic_manifest_schema(broll_index)`, **when** the returned dict is inspected (direct structure walk in tests), **then** every JSON Schema occurrence of `broll_clip_id` has **`enum`** on the **`{"type": "string"}`** branch inside **`anyOf`**, equal to **`sorted(broll_index.clips.keys())`**, and the sibling **`{"type": "null"}`** branch remains present for speaker segments.
7. **Given** `CliRunner` invoking `reel doctor` with mocked Python 3.12 and mocked `ffmpeg`/`ffprobe` on PATH, **when** the command runs, **then** exit code is **0**; **when** `ffprobe` is missing, **then** exit code is **non-zero**.
8. **Given** `CliRunner` invoking `reel validate` with a manifest containing errors, **when** the command runs, **then** exit code is **1**; with only warnings, exit code is **0**.
9. **Given** `validate_manifest(manifest, analysis, broll_index=None)` and a manifest containing a `broll` segment, **when** validation runs, **then** exactly one **`ERR_MISSING_BROLL_INDEX`** error is reported (and CLI omits `--broll-index` behaves the same).

### Requirement traceability (Deliverables → tests)

| RF-01 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| Pydantic v3.0 models | `schema.py` | Model round-trip JSON, forbid extras, invalid `framing_mode`, `OverlayRect` bounds, `pip_position` on speaker rejected |
| Dynamic `broll_clip_id` schema | `build_dynamic_manifest_schema` | Dict walk: `anyOf` keeps `null`; string branch `enum` matches index keys |
| Output timeline helpers | `validator.py` | Cumulative `out_start`/`out_end`; `_reel_duration` equals last `out_end` |
| `ERR_MISSING_BROLL_INDEX` | `validator.py` | `broll_index=None` + b-roll segment → error; with index → absent |
| `ERR_SAFE_ZONE` | `validator.py` | Rect crossing 250/1480/60/900 lower-half rule; skip when `rect is None` |
| `ERR_CHIN_OVERLAP` | `validator.py` | `full_bleed_chin_safe` + `chin_y_p95` + overlay `y1`; skip when `rect is None` |
| `ERR_CLUTTER_CAP` | `validator.py` | Three overlapping overlays (`flash_card`/`info_card`/`cta`) at one output timestamp, including semantic (`rect is None`) |
| `ERR_SPEAKER_ANCHOR` | `validator.py` | Sum of **output** speaker segment durations &lt; 55% fails; ≥ 55% passes |
| `ERR_CONSECUTIVE_BROLL` | `validator.py` | `broll → speaker(0.5s) → broll` fails; accumulated speaker ≥ 1.2s passes; `montage_broll` resets chain |
| `ERR_TRIM_BOUNDS` | `validator.py` | Source trim: negative start, `end <= start`, end beyond source + tolerance |
| `ERR_UNKNOWN_BROLL` | `validator.py` | Missing clip id in index |
| `ERR_REWIND_BUDGET` | `validator.py` | Fourth rewind; output rewind mapped through speaker segments overlaps `analysis.words` in source time |
| `ERR_FLASH_WORD_COUNT` | `validator.py` | Seven-word `flash_card` parses but validator errors |
| `ERR_OUTRO_SPLIT` | `validator.py` | CTA output window vs final segment **output** window; final `speaker` + `is_final_outro` |
| Golden examples | `examples/*` | Full validate passes; PiP on b-roll segments, `pip_position` `none` on speaker |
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
| 2.2 | Append `.gitignore` entries: `.venv/`, `.cache/`, `work/`, `Raw/**/*.mp4`, `Raw/**/*.mov`, `Raw/**/*.MOV`, `Broll/**/*.mp4`, `Broll/**/*.mov`, `Broll/**/*.MOV`, `Export/**/*.mp4`, `Export/**/*.jpg`, `Export/**/*.srt`, `Export/**/*.txt`, `__pycache__/`, `.pytest_cache/`. |

### Step 3 — `src/reel_factory/schema.py`

Define models with **`Literal["3.0"]`** on `schema_version` for `AnalysisResult`, `BrollIndex`, and `ReelManifest`.

**Core timing / analysis models (exact fields per RF-01):**

- `WordTiming`, `PauseWindow`, `FaceMetrics`, `SourceClipInfo`, `AnalysisResult`
- `BrollClipMeta`, `BrollIndex`

**Timeline:**

- `TimelineSegment` with fields: `type: Literal["speaker", "broll", "montage_broll"]`, optional `source_path: str | None`, optional `broll_clip_id: str | None`, `start: float`, `end: float`, `j_cut_lead_sec: float = 0.0`, `pip_position: Literal["none", "bottom_left", "top_left"] = "none"`, `micro_zoom: bool = False`, `is_final_outro: bool = False`.
- `@model_validator(mode="after")` on `TimelineSegment`: enforce mutual exclusivity — `speaker` requires `source_path` and **`pip_position == "none"`**; `broll` / `montage_broll` require `broll_clip_id` (**`pip_position`** may be non-`none` on these types).

**Overlays:**

- `OverlayRect(x1, y1, x2, y2: int)` with field/model validator: **`0 <= x1 < x2 <= 1080`**, **`0 <= y1 < y2 <= 1920`**.
- `OverlayItem` discriminated by `type: Literal["flash_card", "info_card", "cta"]`:
  - Common: `start: float`, `end: float` (**output-timeline** seconds), optional `rect: OverlayRect | None`
  - `flash_card`: `text: str` (**no** word-count validator at parse time; enforced in `validator.py` as **`ERR_FLASH_WORD_COUNT`**)
  - `info_card`: `title: str`, `bullets: list[TimedBullet]` where `TimedBullet(text: str, start: float, end: float)`
  - `cta`: `handle: str`, `tagline: str` (may mirror top-level `CtaSpec`; keep consistent in golden example)

**Other manifest types:**

- `RewindCue(at_sec, duration_sec, sfx: Literal["whoosh"])` — **`at_sec`** on **output timeline**
- `SfxCue(at_sec, kind: Literal["whoosh", "pop"], gain_db: float = -16.0)`
- `CtaSpec(handle, tagline, fade_in_sec: float = 0.2, visible_start_sec: float | None = None)` — optional; when **`None`**, **`validate_manifest`** resolves start from the last **`cta`** overlay **`start`**, then the **`reel_end - 3.0`** fallback (document in model docstring).
- `CoverSpec(source_path, timestamp_sec, title)`
- `ReelManifest` aggregating all RF-01 fields including `segments`, `overlays`, `caption_highlights`, `rewinds`, `sfx_cues`, `cta`, `cover_frame`, plus `framing_mode`, `top_header_text`, `hook_badge_text` (≤ 5 words via Pydantic field validator).

**`build_dynamic_manifest_schema(broll_index: BrollIndex) -> dict`:**

1. Start from `ReelManifest.model_json_schema(mode="validation")` on a **deep copy**.
2. Deep-walk schema definitions; wherever a property is named `broll_clip_id`, locate its **`anyOf`** (or equivalent union) and set **`"enum": sorted(broll_index.clips.keys())`** on the **`{"type": "string"}`** branch only — **do not** remove or alter the **`{"type": "null"}`** branch (required for `speaker` segments).
3. Non-empty enum list; if index empty, use `["__no_clips__"]` only for schema generation tests, not production manifests.
4. Return the mutated dict (never mutate a cached class-level schema in place across calls).

**Preserved invariants:** JSON field names remain snake_case; `schema_version` must be exactly `"3.0"` for the three root documents.

### Step 4 — `src/reel_factory/validator.py`

**`ValidationIssue`:** `code: str`, `severity: Literal["error", "warning"]`, `message: str`, `field: str | None`.

**`validate_manifest(manifest, analysis, broll_index: BrollIndex | None = None) -> list[ValidationIssue]`** — deterministic, no I/O, no side effects.

**Suggested helpers:**

- `_segment_source_duration(segment, analysis, broll_index) -> float`
- `_output_timeline(segments) -> list[tuple[TimelineSegment, float, float]]` — cumulative **`(segment, out_start, out_end)`** with **`out_end - out_start == segment.end - segment.start`**
- `_reel_duration(manifest) -> float` — **`out_end`** of last segment (or `0.0` if empty)
- `_overlays_active_at(t, manifest) -> list[OverlayItem]` — output timeline
- `_resolve_cta_start(manifest) -> float` — `manifest.cta.visible_start_sec`, else last `cta` overlay `start`, else `_reel_duration - 3.0`
- `_output_to_source_in_speaker_segment(seg, out_start, out_time) -> float` — linear map: `seg.start + (out_time - out_start)` for rewind overlap mapping

| Code | Rule |
|------|------|
| `ERR_MISSING_BROLL_INDEX` | If **`broll_index is None`** and any segment has **`type in {"broll", "montage_broll"}`**, emit this **`error`** and **skip** `ERR_UNKNOWN_BROLL` and b-roll portions of `ERR_TRIM_BOUNDS` (still run speaker trim, overlays, anchor, etc.). |
| `ERR_SAFE_ZONE` | For each overlay with **`rect` not None**, enforce `y1 >= 250`, `y2 <= 1480`, `x1 >= 60`, and if `y2 >= 900` then `x2 <= 900`. Skip overlays with **`rect is None`**. |
| `ERR_CHIN_OVERLAP` | If `manifest.framing_mode == "full_bleed_chin_safe"` and `analysis.face.chin_y_p95 is not None`, for lower-half overlays (`y2 >= 900`) with **`rect`**, require `y1 >= chin_y_p95 + 40`. Skip when **`rect is None`**. |
| `ERR_CLUTTER_CAP` | Sample union of all overlay **`start`/`end`** boundaries on the **output timeline** (plus `_reel_duration`); at any sample timestamp, count active overlays with **`type in {"flash_card", "info_card", "cta"}`** — **include semantic overlays (`rect is None`)**; do not count `caption_highlights`; if count **> 2**, error. |
| `ERR_SPEAKER_ANCHOR` | Let **`total = _reel_duration`**. Sum **output durations** `(out_end - out_start)` for segments where **`type == "speaker"`**. If **`speaker_runtime / total < 0.55`** (guard **`total > 0`**), error. `montage_broll` and `broll` do not count as speaker. |
| `ERR_CONSECUTIVE_BROLL` | Walk segments in order. Track **accumulated intervening `speaker` output duration** since the previous **`broll`**. On **`montage_broll`**, reset accumulation (breaks chain). On **`speaker`**, add **`out_end - out_start`** to accumulation. On **`broll`**, if there was a previous **`broll`** and accumulation **< 1.2s**, error; then reset accumulation to **0** after recording the new **`broll`** anchor. Example: **`broll → speaker(0.5s) → broll`** fails. |
| `ERR_TRIM_BOUNDS` | For each segment, **source** trim: `start >= -TRIM_TOLERANCE_SEC`, `end > start`, `end <= source_duration + TRIM_TOLERANCE_SEC`. `source_duration` from `analysis.primary_clip.duration` for `speaker`, else from `broll_index.clips[broll_clip_id].duration` when index present. |
| `ERR_UNKNOWN_BROLL` | When **`broll_index` is not None**: any `broll_clip_id` not in `broll_index.clips`. |
| `ERR_REWIND_BUDGET` | If `len(manifest.rewinds) > 3`, error. For each rewind **`[rw_start, rw_end]`** on the **output timeline** (`at_sec`, `at_sec + duration_sec`), for each **`speaker`** segment with output **`[out_start, out_end]`**, compute overlap on output time; map overlap edges to **source** times via **`_output_to_source_in_speaker_segment`**. If any **`WordTiming`** in **`analysis.words`** overlaps any mapped **source** interval (standard overlap), error. Non-speaker segments do not contribute word overlap (rewind over b-roll only is allowed for Wave 1). |
| `ERR_FLASH_WORD_COUNT` | For each overlay with **`type == "flash_card"`**, if word count **> 6**, error (**sole** enforcement layer; Pydantic must allow over-limit text). |
| `ERR_OUTRO_SPLIT` | Final segment must be **`type == "speaker"`**, **`is_final_outro is True`**. Let **`(final, final_out_start, final_out_end)`** be the last entry from **`_output_timeline`**. **`cta_start = _resolve_cta_start(manifest)`**, **`cta_end = _reel_duration`**. Require **`cta_start >= final_out_start - TRIM_TOLERANCE_SEC`** and **`cta_end <= final_out_end + TRIM_TOLERANCE_SEC`**. |

**Constants:** `TRIM_TOLERANCE_SEC = 0.05` shared by trim and outro checks.

**Negative / out-of-order cases:**

- Missing `chin_y_p95`: skip `ERR_CHIN_OVERLAP` (no error).
- Empty `words` list: rewind overlap check still runs; speaker anchor still runs.
- Duplicate validation calls: same inputs → same ordered issue list (sort by `code`, then `field` for stable CLI output).
- Unknown `schema_version` in JSON: **Pydantic parse error** in CLI before `validate_manifest` (catch `ValidationError`, print Rich error, exit 1).

### Step 5 — `src/reel_factory/cli.py`

- `app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False)`
- **`doctor` command:** Print Python version (require `3.12.x`), `shutil.which("ffmpeg")`, `shutil.which("ffprobe")`; if `ffmpeg -filters` available (optional subprocess with timeout 5s), grep for `drawtext` — **informational warning** if absent, not a failure. Verify workspace dirs exist (`Raw`, `Broll`, `Style`, `Export`, `assets/sfx`, `assets/fonts`) relative to **current working directory** (not package install path). Exit **0** iff Python 3.12 and both `ffmpeg` and `ffprobe` found; else exit **1**.
- **`validate` command:** Options `--manifest`, `--analysis`, optional `--broll-index` (all `Path`). Load JSON, parse into models; pass **`broll_index=None`** when `--broll-index` omitted, else load and parse index; call **`validate_manifest(manifest, analysis, broll_index)`**. Print Rich table: Code, Severity, Field, Message. Exit **0** if no errors; **1** if any error.

**Preserved invariants:** CLI subcommand names `doctor` and `validate`; entrypoint name `reel`.

### Step 6 — Examples (`examples/`)

- **`reel2_sample_analysis.json`:** `schema_version "3.0"`, ~30s `primary_clip`, Hindi-relevant placeholder metadata in `reel_id`, realistic `words` list (~30s span in **source / transcript time**), `face.chin_y_p95` set for chin tests, `safe_y_min` per IG rules.
- **`reel2_broll_index.json`:** At least **3** clips keyed by ids referenced in the golden manifest (screen-free swap b-roll), each with `duration`, `keywords`, `best_start`/`best_end`, `cover_score`.
- **`reel2_golden_manifest.json`:** ~30s parenting talking-head structure: `framing_mode` chosen for safe overlays, **3** screen-free swap **`broll`** segments with **non-`none` `pip_position` where appropriate**, one **`montage_broll`**, speaker anchor ≥ 55% on **output** timeline, overlays within safe zones (and semantic overlays within clutter cap), ≤ 3 rewinds that pass **mapped** word overlap checks, flash cards ≤ 6 words, final **`speaker`** + `is_final_outro: true` with CTA output window inside final segment **output** window; all **`speaker`** segments have **`pip_position: "none"`**.

### Step 7 — Tests (`tests/`)

Remove or replace `tests/test_smoke.py` with:

| File | Cases (minimum) |
|------|-----------------|
| `test_schema.py` | ReelManifest golden parse; extra keys forbidden; `hook_badge` 6-word reject; `OverlayRect` rejects inverted bounds; `speaker` + non-`none` `pip_position` rejected; **seven-word `flash_card` parses**; dynamic schema dict walk (`anyOf` + `enum` on string branch) |
| `test_validator.py` | One fail + one pass (where applicable) per `ERR_*`; golden zero errors; `broll_index=None` missing index; consecutive broll 0.5s speaker gap; rewind mapping through speaker segment |
| `test_cli.py` | `doctor` success/fail PATH; `validate` exit codes; optional golden via `CliRunner` |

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
| **Source vs output time confusion** | Centralize `_output_timeline` and document field semantics in validator module docstring. |
| **Float tolerance** | Central constant `TRIM_TOLERANCE_SEC = 0.05` shared by trim and outro checks. |
| **External timeouts** | `doctor` subprocess for `ffmpeg -filters` uses **5s timeout**; failure treated as “drawtext unknown”, not crash. |
| **Semantic overlays** | `ERR_CLUTTER_CAP` counts them; `ERR_SAFE_ZONE` / `ERR_CHIN_OVERLAP` skip when `rect is None`. |
| **Dynamic schema `null`** | Tests assert `anyOf` structure; enum only on string branch. |
| **Golden manifest drift** | Single committed golden triplet validated in both unit tests and CLI test. |

### Rollback

Revert the implementation PR on `main` (or avoid merging). No database or hosted state; removing `src/reel_factory/` and restoring bootstrap `pyproject.toml` returns the repo to the pre-RF-01 smoke-test state. No downtime.