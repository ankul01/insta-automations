---
plan_id: 20261216-030916-rf-03-local-analyzer-hinglish-word-sync
status: draft
created_at: 2026-12-16T03:09:16Z
---

> **Human Review Required:** Draft technical plan for RF-03. Confirm clarifying defaults before Wave-1 execution.

# RF-03: Local Analyzer (Hinglish Word Sync + MediaPipe Chin) & B-Roll Contact Sheet Prep

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- When `raw_dir` contains multiple video files, which clip should `analyze_reel()` treat as the primary talking-head source? *(Recommended default: the longest-duration file among `*.mp4`, `*.mov`, and `*.MOV` in the directory top level only; tie-break by lexicographic filename.)*
- For Hinglish transcription, should Whisper be forced to a specific language code or left to auto-detect? *(Recommended default: `language=None` (auto) for both `FasterWhisperTranscriber` and `MlxWhisperTranscriber`; persist Whisper’s returned word text without extra transliteration layers in `analysis.json`.)*
- How should `prepare_broll_sheets()` derive `clip_id` for indexed clips and sheet filenames? *(Recommended default: `clip_id` = first 12 hex characters of SHA-256 of the video file bytes; store full `sha256` and `filename` on `BrollClipMeta`.)*
- Should `reel analyze` and `reel broll-prep` require `ffmpeg`/`ffprobe` on `PATH` and exit non-zero when missing (same strictness as `reel doctor` for ffmpeg)? *(Recommended default: yes — fail fast with a clear Rich/Typer error and exit code `1` before invoking backends.)*

### Assumptions

- **Prerequisite:** RF-01 scaffold (`plan/20261216-025015-python-package-scaffold-reelmanifest-v3`) is merged or rebased onto this branch so `src/reel_factory/schema.py`, `src/reel_factory/cli.py` (`typer` app + `reel` console script), and v3.0 models exist. RF-03 **imports** `PauseWindow`, `AnalysisResult`, `BrollClipMeta`, and `BrollIndex` from `reel_factory.schema` and does **not** redefine them.
- If `AnalysisResult` from RF-01 lacks fields required for caching or pause output (`pauses`, `input_fingerprint`), add them **additively** in `schema.py` in the same implementation PR (forbid extras elsewhere unchanged); field types: `pauses: list[PauseWindow]`, `input_fingerprint: str`.
- `WordTiming` field names and JSON shape come **only** from `reel_factory.schema` (RF-01); map Whisper word segments to that model without inventing parallel keys.
- Overlay pixel space remains **1080×1920** per RF-01; chin `y` values written to `FaceMetrics` use that coordinate system.
- Build backend remains **Hatchling** src layout; Python `>=3.12,<3.13`; test runner **pytest** (`[tool.pytest.ini_options] testpaths = ["tests"]`); linter **ruff** (`target-version = "py312"`, `line-length = 100`).
- CI continues `uv sync --group dev` (`.github/workflows/ci.yml`); runtime/media packages are listed under `[project] dependencies` so `uv sync --group dev` installs them without optional extras. `[project.optional-dependencies] mac` holds `mlx-whisper>=0.4` only.
- `ffmpeg` and `ffprobe` are **external** binaries on the host (not Python wheels); subprocess calls use explicit timeouts (default **120s** for `extract_wav_16k`, **60s** for `silencedetect`, **30s** per `ffprobe` duration probe).
- `work/` and `.cache/` are gitignored per RF-01; analyzer writes only under `work/<reel_id>/` and `.cache/models/`.
- **Whisper `av==19.1.0` guard:** never pass video paths into `faster_whisper.WhisperModel.transcribe`; always decode via 16 kHz mono WAV → `soundfile.read` → `float32` NumPy vector.
- MediaPipe uses **Tasks API only:** `mediapipe.tasks.python.vision.FaceLandmarker` with bundled landmark index **152** for chin `y`.

## 2. Scope and Non-Goals

- **In Scope:**
  - `pyproject.toml`: core dependencies `opencv-python-headless>=4.10`, `pillow>=10.4`, `mediapipe>=0.10.14`, `faster-whisper>=1.0`, `soundfile>=0.12`, `numpy>=1.26`; retain RF-01 runtime deps (`pydantic>=2.7`, `typer>=0.12`, `rich>=13.7`); `[mac]` extra `mlx-whisper>=0.4`.
  - `src/reel_factory/analyze.py`: WAV extract, pause detection, pluggable `Transcriber` / `FaceChinDetector`, `analyze_reel()` with fingerprint cache → `work/<reel_id>/analysis.json`.
  - `src/reel_factory/broll_prep.py`: `prepare_broll_sheets()`, `upsert_broll_entry()`, contact sheets under `work/_broll_sheets/`.
  - `src/reel_factory/cli.py`: subcommands `analyze` and `broll-prep` (preserve existing `doctor` / `validate` commands and `reel` entrypoint).
  - Offline unit tests `tests/test_analyze.py` and `tests/test_broll_prep.py` (mocked backends; synthetic media generated in `tmp_path`).
- **Non-Goals:**
  - Manifest authoring, rendering, Antigravity API calls, or automatic LLM tagging of b-roll (human/agent updates `Broll/index.json` only).
  - Downloading Whisper weights or `face_landmarker.task` during CI pytest.
  - Changes to `.github/workflows/**` or `.agent-factory.yml` (protected).
  - Recursive crawling of `Raw/**` or `Broll/**` subfolders unless later RF extends layout.
  - Using deprecated `mediapipe.solutions` or passing `.mp4` directly to faster-whisper.

## 3. Acceptance Criteria

1. **Given** a synthetic WAV with two tone bursts separated by **0.6 s** of silence, **when** `detect_pauses()` runs with defaults (`min_pause_sec=0.35`, `noise_db=-32.0`), **then** at least one `PauseWindow` overlaps that gap with duration ≥ **0.35 s** (± **0.05 s** tolerance).
2. **Given** a `raw_dir` fixture and **mocked** `Transcriber` + `FaceChinDetector`, **when** `analyze_reel(..., force=True)` runs, **then** it writes `work/<reel_id>/analysis.json` that parses as `AnalysisResult` with `schema_version == "3.0"`, non-empty `words`, `pauses`, `face.chin_y_p95`, and `face.safe_y_min`; **when** `analyze_reel(..., force=False)` runs again with the same inputs, **then** mocks are not called again and the returned `AnalysisResult` matches the cached file.
3. **Given** chin samples where **19** frames yield `y=800` and **one** frame yields `y=50` (1080×1920 space), **when** `MediaPipeChinDetector` aggregation runs (or the pure math helper it uses), **then** `chin_y_p95` ≥ **790** and `safe_y_min == min(1480, max(250, chin_y_p95 + 40))`.
4. **Given** a synthetic b-roll video not present in `Broll/index.json`, **when** `prepare_broll_sheets()` runs, **then** it creates a **960×540** JPEG contact sheet with three frames and burned-in labels, prints the new path(s) to stdout; **when** `upsert_broll_entry()` adds that clip and `prepare_broll_sheets()` runs again, **then** no new sheet is produced for that clip.
5. **When** `uv run pytest tests/test_analyze.py tests/test_broll_prep.py` runs on CI (no network), **then** all tests pass.
6. **When** `uv run ruff check .` runs, **then** exit code is **0**.

### Requirement traceability

| Deliverable / constraint | Step(s) | Test case(s) |
|--------------------------|---------|--------------|
| `extract_wav_16k` | Step 3.1 | `test_extract_wav_16k_uses_ffmpeg` (mock subprocess args) |
| `detect_pauses` + FFmpeg parser | Step 3.2 | `test_detect_pauses_finds_06s_gap` |
| `Transcriber` protocol + MLX/Faster impl | Step 3.3–3.4 | `test_faster_whisper_accepts_ndarray_not_mp4`; selection test mocked |
| `FaceChinDetector` + Tasks API | Step 3.5 | `test_chin_y_p95_outlier_resilience`; `test_safe_y_min_clamped` |
| `analyze_reel` + cache | Step 3.6 | `test_analyze_reel_writes_v3_json`; `test_analyze_cache_skips_backends` |
| Whisper `av` guard | Step 3.4, 3.7 | `test_faster_whisper_accepts_ndarray_not_mp4` |
| Injectable/mockable backends | Step 3.7 | all analyze tests use mocks/fakes |
| `prepare_broll_sheets` | Step 4.1 | `test_prepare_broll_sheets_creates_jpeg` |
| `upsert_broll_entry` + skip indexed | Step 4.2 | `test_prepare_skips_after_upsert` |
| `reel analyze` CLI | Step 5.1 | `test_cli_analyze_invokes_analyze_reel` |
| `reel broll-prep` CLI | Step 5.2 | `test_cli_broll_prep_invokes_prepare` |
| `pyproject.toml` deps | Step 2 | CI install + import smoke in tests |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — `pyproject.toml` dependencies

| Order | Action |
|-------|--------|
| 1.1 | Merge RF-01 `pyproject.toml` structure (`reel-factory`, hatchling, `[project.scripts] reel = "reel_factory.cli:app"`) if not already on branch. |
| 1.2 | Add to `[project] dependencies`: `opencv-python-headless>=4.10`, `pillow>=10.4`, `mediapipe>=0.10.14`, `faster-whisper>=1.0`, `soundfile>=0.12`, `numpy>=1.26` (keep `pydantic`, `typer`, `rich`). |
| 1.3 | Set `[project.optional-dependencies] mac = ["mlx-whisper>=0.4"]`; keep RF-01 `media` extra if present or leave as empty placeholder. |
| 1.4 | Preserve `[dependency-groups] dev`, `[tool.ruff]`, `[tool.pytest.ini_options]` blocks unless line-length already **100**. |

### Step 2 — Package exports (additive only)

| Order | Action |
|-------|--------|
| 2.1 | In `src/reel_factory/__init__.py`, **do not** break existing exports; optional re-exports of `analyze_reel`, `prepare_broll_sheets` are allowed but not required. |

### Step 3 — `src/reel_factory/analyze.py`

| Order | Function / type | Specification |
|-------|-----------------|---------------|
| 3.1 | `extract_wav_16k(video_path: Path, out_wav: Path) -> Path` | Verify `ffmpeg` on PATH. Run `ffmpeg -y -i <video> -vn -ac 1 -ar 16000 -c:a pcm_s16le <out_wav>` with timeout **120s**. Create parent dirs; raise `RuntimeError` with stderr on non-zero exit. Return `out_wav`. |
| 3.2 | `detect_pauses(wav_path: Path, min_pause_sec: float = 0.35, noise_db: float = -32.0) -> list[PauseWindow]` | Run `ffmpeg -i wav -af silencedetect=noise={noise_db}dB:d={min_pause_sec} -f null -` (timeout **60s**). Parse lines `silence_start:` / `silence_end:` into `PauseWindow(start=..., end=...)`. Ignore malformed lines; return sorted by `start`. |
| 3.3 | `protocol Transcriber` | Method `transcribe(audio: Path) -> list[WordTiming]` (import `WordTiming` from `reel_factory.schema`). |
| 3.4 | `FasterWhisperTranscriber` | Load model `large-v3-turbo` with `word_timestamps=True`; on recoverable init/transcribe failure, fall back once to `base`. Read WAV via `soundfile.read(..., dtype="float32")` → 1-D `numpy` array → pass to `transcribe(array, ...)`. Map segments to `WordTiming`. |
| 3.5 | `MlxWhisperTranscriber` | Same `transcribe(audio: Path)` contract; use `mlx_whisper` when importable (mac extra). Extract/load audio consistently (WAV path → array) per MLX API. |
| 3.6 | `select_transcriber() -> Transcriber` | If `sys.platform == "darwin"` and `importlib.util.find_spec("mlx_whisper")`, return `MlxWhisperTranscriber`; else `FasterWhisperTranscriber`. |
| 3.7 | `protocol FaceChinDetector` | Method `detect_chin_y_samples(video_path: Path) -> list[float]` in **1080×1920** pixel coordinates. |
| 3.8 | `MediaPipeChinDetector` | Model path `.cache/models/face_landmarker.task`. On first use, download from the official MediaPipe face landmarker URL into that path (create `.cache/models/`); **tests never call this** — use `FakeChinDetector`. Use `FaceLandmarker` Tasks API; sample every **0.5 s** via OpenCV `VideoCapture` + `CAP_PROP_FPS`. For each frame, landmark **#152** normalized `y` → `y_px = int(y_norm * 1920)`. Skip frames with no detection. |
| 3.9 | Chin aggregation helper | `_chin_metrics(samples: list[float]) -> FaceMetrics`: if empty, `chin_y_p95=None`, `safe_y_min=250`; else `chin_y_p95 = float(numpy.percentile(samples, 95))`, `safe_y_min = max(250, min(1480, int(chin_y_p95) + 40))`. |
| 3.10 | `_select_primary_clip(raw_dir: Path) -> Path` | Implement clarifying-default longest-duration rule using `ffprobe` (`format=duration`) on top-level `*.mp4|*.mov|*.MOV`. Raise `FileNotFoundError` if none. |
| 3.11 | `_input_fingerprint(primary: Path, raw_dir: Path) -> str` | `sha256( primary_bytes ‖ reel_factory.analyze.__version__ or fixed "rf03-v1" ‖ sorted sibling metadata )` as lowercase hex. |
| 3.12 | `analyze_reel(raw_dir, reel_id, work_dir=Path("work"), force=False, *, transcriber=None, chin_detector=None) -> AnalysisResult` | Dependency injection kwargs for tests. Resolve `out_dir = work_dir / reel_id`, `analysis_path = out_dir / "analysis.json"`. If `analysis_path` exists, not `force`, and stored `input_fingerprint` matches, load and return. Else: pick primary clip; `extract_wav_16k` → `work_dir/<reel_id>/_cache/primary_16k.wav`; `detect_pauses`; `transcriber.transcribe(wav)`; chin detector on primary video; build `AnalysisResult` with `schema_version="3.0"`, `reel_id`, `primary_clip` (`SourceClipInfo` per schema: path, duration, etc.), `words`, `pauses`, `face`, `input_fingerprint`. Atomic write (`tmp` + `os.replace`). Return model. |

**Preserved invariants:**

- Output JSON remains valid `AnalysisResult` v3.0 for `reel validate --analysis`.
- Cache hit does not mutate `analysis.json` mtime/content.
- CLI/subcommand names added only; `doctor` / `validate` unchanged.

**Negative / out-of-order cases:**

- Missing `raw_dir` or primary clip → raise before backend calls; CLI → exit **1**.
- `ffmpeg`/`ffprobe` missing → raise `RuntimeError`; CLI → exit **1**.
- Transcriber returns zero words → still write analysis with `words=[]` (warnings allowed); do not crash.
- Face detector returns zero samples → `chin_y_p95=None`, `safe_y_min=250`.
- Corrupt cache JSON → treat as miss: recompute when `force=False` (catch `ValidationError`, log warning optional).
- Concurrent writes: atomic replace minimizes torn files; last writer wins.

### Step 4 — `src/reel_factory/broll_prep.py`

| Order | Function | Specification |
|-------|----------|---------------|
| 4.1 | `_load_broll_index(index_path: Path) -> BrollIndex` | If missing, return empty `BrollIndex` per schema (`clips={}`). |
| 4.2 | `_file_sha256(path: Path) -> str` | Streaming hash. |
| 4.3 | `_probe_duration(path: Path) -> float` | `ffprobe` parse `format.duration`. |
| 4.4 | `_extract_frame(video: Path, timestamp_sec: float) -> Image.Image` | OpenCV `VideoCapture` seek; convert BGR→RGB; Pillow `Image`. |
| 4.5 | `_render_contact_sheet(clip_name: str, frames: list[tuple[float, Image.Image]]) -> Image.Image` | Layout three frames side-by-side into **960×540** canvas; scale each frame to **320×540**. Burn in filename + `t=MM:SS.s` with Pillow `ImageDraw` (no `ffmpeg drawtext`). |
| 4.6 | `prepare_broll_sheets(broll_dir=Path("Broll"), index_path=Path("Broll/index.json"), sheets_dir=Path("work/_broll_sheets")) -> list[Path]` | Enumerate top-level videos in `broll_dir`. Load index; skip clips whose `sha256` or `clip_id` already indexed. For each new file: compute `clip_id`, duration, extract frames at **0.2 / 0.5 / 0.8** × duration; save `sheets_dir/<clip_id>.jpg`; append to returned list; **print each path on its own line** to stdout. |
| 4.7 | `upsert_broll_entry(index_path: Path, entry: BrollClipMeta) -> BrollIndex` | Load index; merge `clips[entry.clip_id] = entry`; write to `index_path.tmp` then `os.replace` into place; return updated index. |

**Preserved invariants:**

- Never delete or rewrite unrelated index keys.
- Idempotent sheet generation: indexed clips skipped.

**Negative cases:**

- Empty `broll_dir` → return `[]`.
- Unopenable video → log skip to stderr, continue others.
- Invalid existing `index.json` → raise with parse error (fail fast).

### Step 5 — `src/reel_factory/cli.py` (additive edits)

| Order | Command | Specification |
|-------|---------|---------------|
| 5.1 | `analyze` | Options: `--raw` (existing dir, required), `--reel-id` (required), `--force` flag. Call `analyze_reel`; echo `analysis.json` path; exit **0** on success. |
| 5.2 | `broll-prep` | Options: `--broll-dir` (default `Broll`), `--index` (default `Broll/index.json`). Call `prepare_broll_sheets`; exit **0**; forward printed sheet paths. |

Keep `app = typer.Typer(...)` and existing commands intact.

### Step 6 — Tests (`tests/test_analyze.py`, `tests/test_broll_prep.py`)

| File | Cases |
|------|--------|
| `test_analyze.py` | `detect_pauses` 0.6s gap (generate WAV via `numpy`/scipy or pure PCM in fixture); `analyze_reel` integration with `FakeTranscriber`/`FakeChinDetector`; cache second call `assert mock.call_count == 0`; chin p95/safe_y_min; faster-whisper transcriber receives `ndarray` (mock `WhisperModel.transcribe`); optional CLI via `typer.testing.CliRunner` with patches. |
| `test_broll_prep.py` | Build minimal MP4 or use OpenCV `VideoWriter` in `tmp_path`; assert JPEG size **960×540**; `upsert_broll_entry` then second `prepare_broll_sheets` returns empty list for that clip; atomic index write keeps valid JSON. |

Use `unittest.mock.patch` for `subprocess.run` / `ffmpeg` where needed so CI stays offline. **Do not** remove RF-01 tests; keep total pytest green.

## 5. Verification, Risks & Rollback

### Verification

From repository root (matches `.agent-factory.yml`):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_analyze.py tests/test_broll_prep.py -q
uv run pytest -q
```

Optional local smoke (requires `ffmpeg`, models download on first run):

```bash
uv run reel analyze --raw Raw --reel-id demo --force
uv run reel broll-prep
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **Auth / API keys** | No cloud APIs; local-only Whisper/MediaPipe. Document that first local run downloads models into `.cache/`. |
| **Authorization** | CLI operates on local paths only; no multi-user ACL. |
| **Schema / migration** | Analysis output must stay `AnalysisResult` v3.0 compatible with RF-01 validator; additive fields only. |
| **Backward compatibility** | New CLI commands only; existing `reel validate` inputs unchanged. |
| **External timeouts** | Subprocess timeouts on all `ffmpeg`/`ffprobe` calls; surface clear errors. |
| **`av==19.1.0` / faster-whisper** | Enforce ndarray path in code review + unit test; never pass video paths to `transcribe`. |
| **MediaPipe API removal** | Tasks-only `FaceLandmarker`; pin `mediapipe>=0.10.14`. |
| **CI network / weight download** | Protocol injection defaults in tests; no integration test downloads weights. |
| **MLX optional** | Guard import; Linux CI uses FasterWhisper path only. |
| **Large video memory** | Stream hash/duration; sample chin at 0.5s; avoid loading full video into RAM. |

### Rollback

Revert the RF-03 merge commit. Remove `analyze.py`, `broll_prep.py`, and new tests; restore prior `pyproject.toml` and CLI. Delete local `work/` artifacts if desired. No database or hosted state.