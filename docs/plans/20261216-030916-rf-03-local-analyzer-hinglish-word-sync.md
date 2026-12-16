---
plan_id: 20261216-030916-rf-03-local-analyzer-hinglish-word-sync
status: draft
created_at: 2026-12-16T03:09:16Z
revised_at: 2026-12-16T18:27:02Z
---

> **Human Review Required:** Draft technical plan for RF-03. Human `/revise` (2026-12-16) confirmed defaults and schema/RF-02 alignment; ready for Wave-1 execution unless new blockers appear.

# RF-03: Local Analyzer (Hinglish Word Sync + MediaPipe Chin) & B-Roll Contact Sheet Prep

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- **Prerequisite:** RF-01 scaffold and **merged RF-02** (`reel_factory.media_prep.probe_media()`, `reel prep`, extended `cli.py`) are on `main` and rebased onto the RF-03 branch. RF-03 **imports** `PauseWindow`, `AnalysisResult`, `BrollClipMeta`, `BrollIndex`, `SourceClipInfo`, `FaceMetrics`, and `WordTiming` from `reel_factory.schema` and does **not** redefine them.
- **Primary clip selection (confirmed):** When `raw_dir` contains multiple videos, `analyze_reel()` uses the **longest-duration** file among top-level videos with extensions **`.mp4`, `.mov`, `.m4v`** (case-insensitive); tie-break by lexicographic filename. Durations come from `reel_factory.media_prep.probe_media()`, not ad-hoc `ffprobe` parsing in `analyze.py`.
- **Hinglish transcription (confirmed):** `language=None` (auto) for both `FasterWhisperTranscriber` and `MlxWhisperTranscriber`; persist Whisper’s returned word text in `analysis.json` without extra transliteration layers.
- **B-roll `clip_id` (confirmed):** `clip_id` = first **12** hex characters of SHA-256 of the video file bytes; persist full `sha256` and `filename` on `BrollClipMeta` when upserting (schema fields below).
- **CLI toolchain checks (confirmed):** `reel analyze` and `reel broll-prep` require `ffmpeg`/`ffprobe` on `PATH` and exit **1** with a clear Rich/Typer error before invoking backends (same strictness as `reel doctor` for `ffmpeg`).
- **Schema additions (backward-compatible, P0):** In `schema.py`, add only these optional fields so RF-01 golden fixtures (`examples/reel2_*.json`) still parse under `extra="forbid"`:
  - `AnalysisResult.input_fingerprint: str | None = None` (analyzer writes a non-`None` hex string on new runs).
  - `BrollClipMeta.sha256: str | None = None`, `BrollClipMeta.filename: str | None = None`.
  - If RF-01/RF-02 already define `pauses` on `AnalysisResult`, keep the field; do not rename types.
- **`PauseWindow` shape (P0):** Populate `PauseWindow(start=s, end=e, duration=round(e - s, 4))` using the schema’s `duration` field.
- **`FaceMetrics` shape (P0):** `chin_y_p95 = int(round(float(np.percentile(samples, 95))))` when samples exist; always pass `frame_width=1080`, `frame_height=1920` into `FaceMetrics`. Empty samples → `chin_y_p95=None`, `safe_y_min=250` (still with frame dimensions).
- **`SourceClipInfo`:** Use existing `source_path` (not `path`) when building `primary_clip` in `AnalysisResult`.
- **Media probe reuse (P0):** Use `reel_factory.media_prep.probe_media()` from RF-02 for duration (and any existing normalized metadata) in `_select_primary_clip()` and b-roll duration; do **not** duplicate `ffprobe` duration parsers in RF-03 modules.
- `WordTiming` field names and JSON shape come **only** from `reel_factory.schema`; map Whisper word segments without inventing parallel keys.
- Overlay pixel space remains **1080×1920** per RF-01; chin `y` values use that coordinate system before aggregation.
- Build backend remains **Hatchling** src layout; Python `>=3.12,<3.13`; test runner **pytest** (`[tool.pytest.ini_options] testpaths = ["tests"]`); linter **ruff** (`target-version = "py312"`, `line-length = 100`). Preserve RF-02 `tests/conftest.py` (extend only if needed; do not remove RF-01/RF-02 fixtures).
- CI continues `uv sync --group dev` (`.github/workflows/ci.yml`); analyzer/media packages under `[project] dependencies`. Preserve RF-02’s `numpy>=1.26` and `soundfile>=0.12`. `[project.optional-dependencies] mac` uses PEP 508: `mlx-whisper>=0.4; sys_platform == 'darwin' and platform_machine == 'arm64'` so universal lock resolution does not fail on Linux CI.
- `ffmpeg` and `ffprobe` are **external** binaries; subprocess calls use explicit timeouts (default **120s** for `extract_wav_16k`, **60s** for `silencedetect`, reuse RF-02 timeout conventions for `probe_media()` where applicable).
- `work/` and `.cache/` are gitignored per RF-01; analyzer writes under `work/<reel_id>/` and `.cache/models/`.
- **Whisper `av==19.1.0` guard:** never pass video paths into `faster_whisper.WhisperModel.transcribe`; decode via 16 kHz mono WAV → `soundfile.read` → `float32` NumPy vector.
- **MLX defaults (P0):** `MlxWhisperTranscriber` uses `path_or_hf_repo="mlx-community/whisper-large-v3-turbo"` with one-time fallback to `"mlx-community/whisper-base-mlx"`, `word_timestamps=True`, `language=None`.
- **Cache fingerprint (P1):** `_input_fingerprint(primary)` = lowercase hex `SHA-256(file_digest(primary_bytes) ‖ "rf03-v1")` only—**do not** hash sibling files in `raw_dir` (e.g. editing `Raw/concept.txt` must not invalidate Whisper cache).
- MediaPipe uses **Tasks API only:** `mediapipe.tasks.python.vision.FaceLandmarker` with landmark index **152** for chin `y`; BGR→RGB before `mp.Image(SRGB)`; guard `CAP_PROP_FPS <= 0` → **30.0**; cap sampled frames at **240**.

## 2. Scope and Non-Goals

- **In Scope:**
  - `pyproject.toml`: add `opencv-python-headless>=4.10`, `pillow>=10.4`, `mediapipe>=0.10.14`, `faster-whisper>=1.0`; retain RF-01/RF-02 runtime deps (`pydantic`, `typer`, `rich`, `numpy>=1.26`, `soundfile>=0.12`); `[mac]` extra with ARM64 Darwin marker for `mlx-whisper`.
  - `src/reel_factory/schema.py`: additive optional fields on `AnalysisResult` and `BrollClipMeta` (see Assumptions).
  - `src/reel_factory/analyze.py`: WAV extract, pause detection, pluggable `Transcriber` / `FaceChinDetector`, `analyze_reel()` with primary-only fingerprint cache → `work/<reel_id>/analysis.json`.
  - `src/reel_factory/broll_prep.py`: FFmpeg frame extract + Pillow `ImageOps.contain` tiles, `prepare_broll_sheets()`, `upsert_broll_entry()`, sheets under `work/_broll_sheets/`.
  - `src/reel_factory/cli.py`: subcommands `analyze` and `broll-prep` **additively** (preserve `doctor`, `validate`, **`prep`** from RF-02).
  - Offline unit tests `tests/test_analyze.py` and `tests/test_broll_prep.py` (mocked backends; synthetic media in `tmp_path`).
- **Non-Goals:**
  - Manifest authoring, rendering, Antigravity API calls, or automatic LLM tagging of b-roll (human/agent updates `Broll/index.json` only).
  - Downloading Whisper weights or `face_landmarker.task` during CI pytest.
  - Changes to `.github/workflows/**` or `.agent-factory.yml` (protected).
  - Recursive crawling of `Raw/**` or `Broll/**` subfolders unless a later RF extends layout.
  - Using deprecated `mediapipe.solutions`, OpenCV seek for b-roll stills, or passing `.mp4` directly to faster-whisper.
  - Replacing or regressing RF-02 `media_prep`, `reel prep`, or shared `conftest.py` behavior.

## 3. Acceptance Criteria

1. **Given** a synthetic WAV with two tone bursts separated by **0.6 s** of silence, **when** `detect_pauses()` runs with defaults (`min_pause_sec=0.35`, `noise_db=-32.0`), **then** at least one `PauseWindow` overlaps that gap with `duration` ≥ **0.35 s** (± **0.05 s** tolerance) and each window has `duration=round(end - start, 4)`.
2. **Given** a `raw_dir` fixture and **mocked** `Transcriber` + `FaceChinDetector`, **when** `analyze_reel(..., force=True)` runs, **then** it writes `work/<reel_id>/analysis.json` that parses as `AnalysisResult` with `schema_version == "3.0"`, non-empty `words`, `pauses` with populated `duration`, `face.chin_y_p95`, `face.safe_y_min`, `face.frame_width==1080`, `face.frame_height==1920`, `primary_clip.source_path` set, and non-`None` `input_fingerprint`; **when** `analyze_reel(..., force=False)` runs again with the same primary file, **then** mocks are not called again and the returned `AnalysisResult` matches the cached file.
3. **Given** chin samples where **20** frames yield `y=800` and **one** frame yields `y=1700` (1080×1920 space), **when** chin aggregation runs (pure helper or `MediaPipeChinDetector` path), **then** `chin_y_p95 < 900` (upper-tail outlier resistance, not `max()`); **given** resulting `chin_y_p95`, **then** `safe_y_min == max(250, min(1480, chin_y_p95 + 40))` including clamp tests at both **250** and **1480** bounds.
4. **Given** a synthetic b-roll video not present in `Broll/index.json`, **when** `prepare_broll_sheets()` runs, **then** it creates a **960×540** JPEG contact sheet with three frames (FFmpeg-sourced PNG tiles, aspect preserved via `ImageOps.contain` on **320×540** dark backgrounds), burned-in labels, prints new path(s) to stdout; **when** `upsert_broll_entry()` adds that clip and `prepare_broll_sheets()` runs again, **then** no new sheet is produced for that clip.
5. **Given** RF-01 examples `examples/reel2_*.json`, **when** loaded as `AnalysisResult`, **then** parsing still succeeds with `extra="forbid"` after schema additive changes.
6. **When** `uv run pytest tests/test_analyze.py tests/test_broll_prep.py` runs on CI (no network), **then** all tests pass without breaking existing RF-01/RF-02 tests.
7. **When** `uv run ruff check .` runs, **then** exit code is **0**.

### Requirement traceability

| Deliverable / constraint | Step(s) | Test case(s) |
|--------------------------|---------|--------------|
| Schema optional fields + golden JSON | Step 1.5 | `test_examples_reel2_still_parse` (or existing RF-01 fixture test extended) |
| `extract_wav_16k` | Step 3.1 | `test_extract_wav_16k_uses_ffmpeg` (mock subprocess args) |
| `detect_pauses` + EOF `silence_start` | Step 3.2 | `test_detect_pauses_finds_06s_gap`; `test_detect_pauses_trailing_silence_start` |
| `probe_media` primary selection | Step 3.10 | `test_select_primary_clip_longest` (mock `probe_media`) |
| `Transcriber` + MLX HF IDs | Step 3.3–3.5 | `test_faster_whisper_accepts_ndarray_not_mp4`; `test_mlx_repo_defaults` (mocked) |
| `FaceChinDetector` + Tasks API guards | Step 3.8–3.9 | `test_chin_y_p95_high_outlier_resistance`; `test_safe_y_min_clamped_250_and_1480` |
| `analyze_reel` + primary-only cache | Step 3.11–3.12 | `test_analyze_reel_writes_v3_json`; `test_analyze_cache_skips_backends`; `test_fingerprint_ignores_sibling_txt` |
| Whisper `av` guard | Step 3.4 | `test_faster_whisper_accepts_ndarray_not_mp4` |
| FFmpeg b-roll frames + contain | Step 4.4–4.5 | `test_prepare_broll_landscape_not_stretched` |
| `prepare_broll_sheets` | Step 4.6 | `test_prepare_broll_sheets_creates_jpeg` |
| `upsert_broll_entry` + skip indexed | Step 4.7 | `test_prepare_skips_after_upsert` |
| `reel analyze` / `broll-prep` CLI | Step 5.1–5.2 | `test_cli_analyze_invokes_analyze_reel`; `test_cli_broll_prep_invokes_prepare` |
| Preserve `reel prep` | Step 5 | existing RF-02 CLI tests remain green |
| `pyproject.toml` deps + mac marker | Step 1 | CI `uv sync --group dev` + import smoke |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — `pyproject.toml` dependencies

| Order | Action |
|-------|--------|
| 1.1 | Start from merged RF-02 `pyproject.toml` (`reel-factory`, hatchling, RF-02 media deps including `numpy>=1.26`, `soundfile>=0.12`). |
| 1.2 | Add to `[project] dependencies`: `opencv-python-headless>=4.10`, `pillow>=10.4`, `mediapipe>=0.10.14`, `faster-whisper>=1.0` (keep `pydantic`, `typer`, `rich`, existing RF-02 packages). |
| 1.3 | Set `[project.optional-dependencies] mac = ["mlx-whisper>=0.4; sys_platform == 'darwin' and platform_machine == 'arm64'"]`; preserve RF-02 `media` extra if present. |
| 1.4 | Preserve `[dependency-groups] dev`, `[tool.ruff]`, `[tool.pytest.ini_options]` unless line-length already **100**. |

### Step 1.5 — `src/reel_factory/schema.py` (additive only)

| Order | Action |
|-------|--------|
| 1.5.1 | Add `input_fingerprint: str \| None = None` to `AnalysisResult`. |
| 1.5.2 | Add `sha256: str \| None = None`, `filename: str \| None = None` to `BrollClipMeta`. |
| 1.5.3 | Do not change required fields on existing models; verify `examples/reel2_*.json` still validate. |

### Step 2 — Package exports (additive only)

| Order | Action |
|-------|--------|
| 2.1 | In `src/reel_factory/__init__.py`, **do not** break existing exports; optional re-exports of `analyze_reel`, `prepare_broll_sheets` are allowed but not required. |

### Step 3 — `src/reel_factory/analyze.py`

| Order | Function / type | Specification |
|-------|-----------------|---------------|
| 3.1 | `extract_wav_16k(video_path: Path, out_wav: Path) -> Path` | Verify `ffmpeg` on PATH. Run `ffmpeg -y -i <video> -vn -ac 1 -ar 16000 -c:a pcm_s16le <out_wav>` with timeout **120s**. Create parent dirs; raise `RuntimeError` with stderr on non-zero exit. Return `out_wav`. |
| 3.2 | `detect_pauses(wav_path: Path, min_pause_sec: float = 0.35, noise_db: float = -32.0) -> list[PauseWindow]` | Run `ffmpeg -i wav -af silencedetect=noise={noise_db}dB:d={min_pause_sec} -f null -` (timeout **60s**). Parse `silence_start:` / `silence_end:` (case-sensitive labels as emitted by FFmpeg). Build `PauseWindow(start, end, duration=round(end - start, 4))`. If a trailing `silence_start` has no matching `silence_end` (EOF), close using WAV duration from `probe_media(wav_path)` or `soundfile.info`—do not drop the pause. Ignore malformed lines; return sorted by `start`. |
| 3.3 | `protocol Transcriber` | Method `transcribe(audio: Path) -> list[WordTiming]`. |
| 3.4 | `FasterWhisperTranscriber` | Load model `large-v3-turbo` with `word_timestamps=True`, `language=None`; on recoverable init/transcribe failure, fall back once to `base`. Read WAV via `soundfile.read(..., dtype="float32")` → 1-D `numpy` array → `transcribe(array, ...)`. Map segments to `WordTiming`. |
| 3.5 | `MlxWhisperTranscriber` | Same contract; default `path_or_hf_repo="mlx-community/whisper-large-v3-turbo"`, fallback `"mlx-community/whisper-base-mlx"`, `word_timestamps=True`, `language=None`. Load audio from WAV path consistently with MLX API. |
| 3.6 | `select_transcriber() -> Transcriber` | If `sys.platform == "darwin"` and `platform.machine() == "arm64"` and `importlib.util.find_spec("mlx_whisper")`, return `MlxWhisperTranscriber`; else `FasterWhisperTranscriber`. |
| 3.7 | `protocol FaceChinDetector` | Method `detect_chin_y_samples(video_path: Path) -> list[float]` in **1080×1920** coordinates. |
| 3.8 | `MediaPipeChinDetector` | Model `.cache/models/face_landmarker.task`; download on first use (tests use `FakeChinDetector`). OpenCV `VideoCapture`; if `CAP_PROP_FPS <= 0`, use **30.0**. Sample every **0.5 s**; stop after **240** frames. Convert frame BGR→RGB → `mp.ImageFormat.SRGB` → `FaceLandmarker`; landmark **#152** → `y_px = int(y_norm * 1920)`. Skip undetected frames. |
| 3.9 | `_chin_metrics(samples: list[float]) -> FaceMetrics` | If empty: `chin_y_p95=None`, `safe_y_min=250`, `frame_width=1080`, `frame_height=1920`. Else: `chin_y_p95 = int(round(float(np.percentile(samples, 95))))`, `safe_y_min = max(250, min(1480, chin_y_p95 + 40))`, same frame dimensions. |
| 3.10 | `_select_primary_clip(raw_dir: Path) -> Path` | List top-level files with suffix in `{".mp4", ".mov", ".m4v"}` (case-insensitive). For each, `probe_media(path)` duration; pick longest; tie-break lexicographic `name`. Raise `FileNotFoundError` if none. |
| 3.11 | `_input_fingerprint(primary: Path) -> str` | `hashlib.file_digest(primary.open("rb"), "sha256").hexdigest()` concatenated with salt `"rf03-v1"` (e.g. `sha256(digest_bytes + b"rf03-v1").hexdigest()` or documented equivalent)—**primary file only**. |
| 3.12 | `analyze_reel(raw_dir, reel_id, work_dir=Path("work"), force=False, *, transcriber=None, chin_detector=None) -> AnalysisResult` | Injection kwargs for tests. `out_dir = work_dir / reel_id`, `analysis_path = out_dir / "analysis.json"`. Cache hit when file exists, not `force`, and stored `input_fingerprint` matches `_input_fingerprint(primary)`. Else: primary clip → `extract_wav_16k` → `work_dir/<reel_id>/_cache/primary_16k.wav`; `detect_pauses`; transcribe; chin on primary video; build `AnalysisResult` with `schema_version="3.0"`, `reel_id`, `primary_clip` (`SourceClipInfo` with `source_path`, duration from `probe_media`), `words`, `pauses`, `face`, `input_fingerprint`. Atomic write (`tmp` + `os.replace`). |

**Preserved invariants:**

- Output JSON validates as `AnalysisResult` v3.0 for `reel validate --analysis`.
- Cache hit does not mutate `analysis.json` mtime/content.
- RF-02 commands unchanged; only `analyze` / `broll-prep` added.

**Negative / out-of-order cases:**

- Missing `raw_dir` or primary clip → raise before backends; CLI → exit **1**.
- `ffmpeg`/`ffprobe` missing → `RuntimeError`; CLI → exit **1**.
- Zero words → write `words=[]` (warn optional).
- Zero chin samples → `chin_y_p95=None`, `safe_y_min=250`.
- Corrupt cache JSON → cache miss on `force=False` (`ValidationError`).
- Sibling non-video file changes do not change `input_fingerprint`.

### Step 4 — `src/reel_factory/broll_prep.py`

| Order | Function | Specification |
|-------|----------|---------------|
| 4.1 | `_load_broll_index(index_path: Path) -> BrollIndex` | If missing, empty `BrollIndex` (`clips={}`). |
| 4.2 | `_file_sha256(path: Path) -> str` | Streaming hash (`hashlib.file_digest` or equivalent). |
| 4.3 | `_probe_duration(path: Path) -> float` | Delegate to `reel_factory.media_prep.probe_media(path)` for duration. |
| 4.4 | `_extract_frame_ffmpeg(video: Path, timestamp_sec: float) -> Image.Image` | `ffmpeg -ss {t} -i {video} -frames:v 1 -f image2pipe -vcodec png -` (timeout **30s**); read PNG bytes → Pillow `Image.open(BytesIO)`. Handles HEVC/rotation metadata vs OpenCV seek. |
| 4.5 | `_fit_tile(img: Image.Image, size=(320, 540)) -> Image.Image` | Dark background `320×540`; `ImageOps.contain(img, size, method=Image.Resampling.LANCZOS)` centered—no stretch. |
| 4.6 | `_render_contact_sheet(clip_name: str, frames: list[tuple[float, Image.Image]]) -> Image.Image` | **960×540** canvas; three `_fit_tile` columns; burn filename + `t=MM:SS.s` via `ImageDraw`. |
| 4.7 | `prepare_broll_sheets(broll_dir=Path("Broll"), index_path=Path("Broll/index.json"), sheets_dir=Path("work/_broll_sheets")) -> list[Path]` | Top-level videos with suffixes `{".mp4", ".mov", ".m4v"}` case-insensitive. Skip if `sha256` or `clip_id` already in index. New clips: `clip_id` = first 12 hex of SHA-256; frames at **0.2 / 0.5 / 0.8** × duration; save `sheets_dir/<clip_id>.jpg`; print each path line to stdout. |
| 4.8 | `upsert_broll_entry(index_path: Path, entry: BrollClipMeta) -> BrollIndex` | Merge `clips[entry.clip_id] = entry` (populate `sha256`, `filename` when known); atomic `tmp` + `os.replace`. |

**Preserved invariants:**

- Never delete unrelated index keys.
- Idempotent sheet generation for indexed clips.

**Negative cases:**

- Empty `broll_dir` → `[]`.
- FFmpeg failure for one clip → log stderr, skip clip, continue.
- Invalid `index.json` → fail fast with parse error.

### Step 5 — `src/reel_factory/cli.py` (additive edits)

| Order | Command | Specification |
|-------|---------|---------------|
| 5.1 | `analyze` | `--raw` (required dir), `--reel-id` (required), `--force`. Preflight `ffmpeg`/`ffprobe`. Call `analyze_reel`; print `analysis.json` path; exit **0** on success. |
| 5.2 | `broll-prep` | `--broll-dir` (default `Broll`), `--index` (default `Broll/index.json`). Preflight `ffmpeg`. Call `prepare_broll_sheets`; exit **0**. |

Keep `app = typer.Typer(...)`, **`doctor`**, **`validate`**, and RF-02 **`prep`** intact.

### Step 6 — Tests (`tests/test_analyze.py`, `tests/test_broll_prep.py`)

| File | Cases |
|------|--------|
| `test_analyze.py` | Pause 0.6s gap + `duration` field; trailing `silence_start` without `silence_end`; `analyze_reel` with fakes; cache skip; fingerprint unchanged when sibling `.txt` added; high outlier AC #3; `safe_y_min` clamps at 250 and 1480; ndarray-only faster-whisper mock; optional CLI via `CliRunner`. |
| `test_broll_prep.py` | Minimal MP4 fixture; JPEG **960×540**; landscape clip tiles not stretched (`ImageOps.contain` behavior); `upsert_broll_entry` + skip; atomic index JSON. |

Use `unittest.mock.patch` for subprocess/ffmpeg and `probe_media` where needed. **Do not** remove or break RF-01/RF-02 tests or `tests/conftest.py`. Keep full `pytest` green.

## 5. Verification, Risks & Rollback

### Verification

From repository root (matches `.agent-factory.yml`):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_analyze.py tests/test_broll_prep.py -q
uv run pytest -q
```

Optional local smoke (requires `ffmpeg`, model download on first run):

```bash
uv run reel analyze --raw Raw --reel-id demo --force
uv run reel broll-prep
```

Confirm RF-02 commands still work: `uv run reel doctor`, `uv run reel prep --help`.

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **Auth / API keys** | No cloud APIs in analyzer path; local Whisper/MediaPipe; MLX pulls from HuggingFace only when mac extra installed locally. |
| **Schema / migration** | Optional defaults on new fields; golden `examples/reel2_*.json` must parse with `extra="forbid"`. |
| **RF-02 regression** | Reuse `probe_media`; additive CLI only; run full pytest. |
| **`av==19.1.0` / faster-whisper** | Ndarray-only transcribe + unit test. |
| **Linux CI + mlx-whisper** | PEP 508 marker on mac extra; `select_transcriber` ARM64 guard. |
| **iPhone HEVC / rotation** | B-roll frames via FFmpeg image2pipe, not OpenCV seek. |
| **MediaPipe sampling** | FPS fallback, frame cap, RGB input format. |
| **CI offline** | Injected fakes; no weight downloads in pytest. |
| **External timeouts** | Timeouts on all FFmpeg subprocesses. |

### Rollback

Revert the RF-03 merge commit. Remove `analyze.py`, `broll_prep.py`, new tests, and schema optional fields if added solely for RF-03; restore prior `pyproject.toml` and CLI. Delete local `work/` artifacts if desired. No database or hosted state.