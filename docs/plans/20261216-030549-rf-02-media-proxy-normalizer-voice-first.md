---
plan_id: 20261216-030549-rf-02-media-proxy-normalizer-voice-first
status: draft
created_at: 2026-12-16T03:05:49Z
---

# RF-02: Media Proxy Normalizer & Voice-First Audio Engine

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- When should `normalize_to_proxy()` upscale sub-1080 sources with Lanczos + `unsharp`? *(Recommended default: only when the caller passes `target_height: int = 1080` explicitly; default `target_height=None` preserves source height after CFR/bt709 normalization.)*
- For `reel prep --input <path>`, how should directories be walked and failures reported? *(Recommended default: recurse one level for files only if path is a directory; accept `.mp4`, `.mov`, `.MOV`, `.m4v`; skip other extensions with a Rich yellow warning; exit `0` if at least one file normalized successfully, `1` if no inputs found or every file failed.)*
- If `deepfilternet-slim` is installed but its denoiser throws at runtime, should processing continue? *(Recommended default: log a Rich warning and fall back to FFmpeg `afftdn=nf=-25`, same as when the package is not installed.)*
- Should stale proxy cache entries be rebuilt automatically when the normalization version salt changes? *(Recommended default: yes — include a `PROXY_NORM_VERSION` string in the cache key; never reuse a file whose name only matches the raw SHA-256 of source bytes without that salt.)*

### Assumptions

- **RF-01 layout on the integration branch:** `src/reel_factory/` exists with `cli.py` (`typer` app, console script `reel = "reel_factory.cli:app"`), `schema.py` (including `SfxCue`), Hatchling src layout, and `uv sync --group dev` installing runtime + dev groups per RF-01 plan. Current `main` snapshot may still be bootstrap-only; the coding agent rebases onto merged RF-01 or lands RF-01 first before RF-02 code.
- **Subprocess I/O:** FFmpeg/ffprobe invoked via `subprocess.run` with argument lists (no shell), `check=False`, captured stderr; per-invocation timeout via `subprocess` timeout or `AbortController`-style deadline (**300s** for normalize, **120s** for trim/audio, **60s** for probe) to avoid CI hangs.
- **`SourceClipInfo` lives in `schema.py`:** RF-02 adds probe fields (`width`, `height`, `fps`, `color_transfer`, `is_hdr`) additively without breaking RF-01 JSON fixtures (`duration`, `path` remain as RF-01 defines them).
- **`SfxCue` import:** `master_voice_audio` accepts `list[SfxCue]` imported from `reel_factory.schema` (`at_sec`, `kind: Literal["whoosh", "pop"]`, `gain_db: float = -16.0`).
- **CI FFmpeg:** `ubuntu-latest` runners expose `ffmpeg` and `ffprobe` on `PATH` (not installed by this repo’s workflows — workflows under `.github/workflows/**` stay unchanged). Tests call `shutil.which("ffmpeg")` and `pytest.skip` only as a last resort with a clear message; primary gate is acceptance criteria on Linux CI.
- **`numpy` / `soundfile`:** Added to `[project] dependencies` (core runtime), not only an optional extra; `deepfilternet-slim` remains in `[project.optional-dependencies] media` and is never imported at module import time.
- **No `drawtext`:** No FFmpeg filter graph in RF-02 uses `drawtext` (macOS Homebrew FFmpeg constraint from requirement).

## 2. Scope and Non-Goals

- **In Scope:**
  - New module `src/reel_factory/media_prep.py` with `probe_media`, `normalize_to_proxy`, `prep_speaker_av`, `master_voice_audio`, `concat_av_segments`.
  - Additive `pyproject.toml` dependency entries: `numpy>=1.26`, `soundfile>=0.12`; optional extra `media` includes `deepfilternet-slim` with graceful absence.
  - Additive `schema.py` fields on `SourceClipInfo` required by `probe_media` (if not already present).
  - Additive `cli.py` subcommand `reel prep --input <file_or_dir>` pre-warming `.cache/proxies/` and printing Rich table of probed specs.
  - New offline test module `tests/test_media_prep.py` using FFmpeg `testsrc2` + `sine` synthetic clips generated in fixtures (no committed binary media).
  - Small private helpers inside `media_prep.py` (e.g. `_run_ffmpeg`, `_ffprobe_json`, `_proxy_cache_key`, `_ffmpeg_has_filter`) — no separate package unless file exceeds ~400 lines.

- **Non-Goals:**
  - Manifest validation, rendering pipeline, caption burn-in, b-roll indexing, or transcription.
  - Background music beds, score tracks, or automatic SFX discovery (only explicit `SfxCue` list).
  - FFmpeg `drawtext`, HyperFrames, cloud transcode APIs, or network calls in tests.
  - Changes to **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Installing `deepfilternet-slim` in CI (tests assert fallback path without it).

## 3. Acceptance Criteria

1. **Given** synthetic SDR and HDR-tagged clips generated via FFmpeg in `tests/test_media_prep.py`, **when** `probe_media(path)` runs, **then** returned `SourceClipInfo` matches known duration (±0.05s), width, height, fps (±0.1), `is_hdr` true iff `color_transfer` ∈ `{"arib-std-b67", "smpte2084"}`.
2. **Given** a VFR or arbitrary-fps synthetic MP4, **when** `normalize_to_proxy(src, cache_dir)` runs, **then** output exists under `cache_dir/<hash>.mp4`, ffprobe reports `30/1` (or equivalent) frame rate, `pix_fmt=yuv420p`, and BT.709 color metadata; **when** called again without source change, **then** the same path is returned and FFmpeg is not re-run (assert via subprocess spy or mtime unchanged within test window).
3. **Given** a normalized proxy and trim window `(start, end)`, **when** `prep_speaker_av(proxy, start, end, out_path)` runs, **then** `abs(video_stream.duration - audio_stream.duration) <= 0.04` seconds per ffprobe.
4. **Given** a mono narration WAV and two `SfxCue` entries with tiny generated whoosh/pop files in `sfx_dir`, **when** `master_voice_audio(...)` runs without `deepfilternet-slim` installed, **then** processing completes using `afftdn` fallback; integrated loudness is **−14 ± 1.5 LUFS** (measured via FFmpeg `loudnorm` print_format=json first pass or `ebur128` on the output).
5. **Given** three short A/V segments from `prep_speaker_av`, **when** `concat_av_segments` joins them, **then** output duration equals sum of segment durations within **0.05s** and has both video and audio streams.
6. **Given** `uv run pytest tests/test_media_prep.py` and `uv run ruff check .` on Python 3.12, **then** both exit **0** with no network access.
7. **Given** `reel prep --input <synthetic_file>` via `CliRunner`, **when** the command succeeds, **then** Rich stdout includes a table row with width, height, fps, HDR flag, and proxy cache path.

### Requirement traceability (Deliverables → tests)

| RF-02 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| `probe_media` | `media_prep.probe_media` | SDR synthetic clip; HDR metadata clip; invalid path raises |
| `normalize_to_proxy` | `media_prep.normalize_to_proxy` | 30fps/yuv420p/bt709; cache hit; HDR branch or zscale fallback branch |
| `prep_speaker_av` | `media_prep.prep_speaker_av` | A/V duration lock ≤ 0.04s |
| `master_voice_audio` | `media_prep.master_voice_audio` | LUFS band; afftdn fallback without deepfilter |
| `concat_av_segments` | `media_prep.concat_av_segments` | Three clips, total duration |
| `reel prep` CLI | `cli.prep` | CliRunner table output + exit code |
| `pyproject` deps | `pyproject.toml` | Import `numpy`, `soundfile`; optional deepfilter not required |
| No `drawtext` | all filter strings | Static assert / grep test that no graph contains `drawtext` |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — `pyproject.toml` (additive)

| Order | Action |
|------|--------|
| 1.1 | Append `numpy>=1.26` and `soundfile>=0.12` to `[project] dependencies` (alongside RF-01 runtime deps). |
| 1.2 | Extend `[project.optional-dependencies] media` to list `deepfilternet-slim` (pin loosely, e.g. `deepfilternet-slim>=0.5`); document in comment that import is optional at runtime. |
| 1.3 | Preserve `[dependency-groups] dev`, `[tool.ruff]`, `[tool.pytest.ini_options]`, `[project.scripts]`, and build-system blocks from RF-01. |

### Step 2 — `src/reel_factory/schema.py` (additive)

| Order | Action |
|------|--------|
| 2.1 | On `SourceClipInfo`, ensure fields: `path: str`, `duration: float`, `width: int`, `height: int`, `fps: float`, `color_transfer: str \| None = None`, `is_hdr: bool = False`. Use defaults so existing RF-01 JSON examples still parse. |
| 2.2 | **Preserved invariants:** `SfxCue`, `ReelManifest`, and all RF-01 exports remain importable unchanged. |

### Step 3 — `src/reel_factory/media_prep.py` (new)

| Order | Action |
|------|--------|
| 3.1 | Module constants: `PROXY_NORM_VERSION = "rf02-v1"`, `HDR_TRANSFERS = frozenset({"arib-std-b67", "smpte2084"})`, `LIP_SYNC_MAX_DELTA_SEC = 0.04`, `DEFAULT_SFX_GAIN_DB = -16.0`, subprocess timeouts as in Assumptions. |
| 3.2 | **`probe_media(path: Path) -> SourceClipInfo`:** Run `ffprobe -v error -show_format -show_streams -of json`. Parse first video stream for width, height, `avg_frame_rate` (or `r_frame_rate`) → float fps; `duration` from stream or format; `color_transfer` from `color_transfer` tag or `side_data` where present; set `is_hdr` from membership in `HDR_TRANSFERS`. Map `path` to resolved string. Raise `MediaPrepError` (subclass of `RuntimeError`) on missing file, non-zero ffprobe, or no video stream. |
| 3.3 | **`normalize_to_proxy(src, cache_dir=Path(".cache/proxies"), target_height: int \| None = None) -> Path`:** Ensure `cache_dir.mkdir(parents=True, exist_ok=True)`. Cache key `sha256(file_bytes + PROXY_NORM_VERSION.encode()).hexdigest()` → `cache_dir / f"{digest}.mp4"`. If file exists, return immediately. Build video filter chain: (optional HDR) tone-map branch; `fps=30`; format `yuv420p`; colorspace bt709 via `colorspace=all=bt709` or explicit `setparams` as needed; if `target_height` set and `probe height < target_height`, prepend `scale=-2:{target_height}:flags=lanczos,unsharp=5:5:0.45:5:5:0.0`. **HDR branch:** if `probe_media(src).is_hdr` and `_ffmpeg_has_filter("zscale")`, apply exact chain from requirement: `zscale=t=linear:npl=100,format=gbrpf32le,tonemap=hable,zscale=p=bt709:t=bt709:m=bt709:r=tv,format=yuv420p`; **fallback:** if HDR but no `zscale`, log warning and use `tonemap=tonemap=hable:desat=0` + `zscale` omission (bt709 `colorspace` only). Encode: `libx264` `-pix_fmt yuv420p`, audio copied or re-encoded to AAC if present (`-c:a aac`); never use `drawtext`. |
| 3.4 | **`prep_speaker_av(proxy_path, start, end, out_path) -> Path`:** Single FFmpeg invocation with `-ss {start} -to {end}` **before** `-i` (input seek) or input-side seek plus re-encode — implementer picks one consistent pattern; **must** re-encode video (`libx264`, `fps=30`, `yuv420p`) and audio (`aac`) in one graph so lengths match. Validate `end > start`. |
| 3.5 | **`master_voice_audio(voice_wav, sfx_cues, sfx_dir, out_wav) -> Path`:** (A) Decode narration to WAV if needed via FFmpeg. (B) Voice chain order: `highpass=f=80` → denoise (`_apply_denoise()`: try `deepfilternet-slim` Python path on PCM loaded via `soundfile`, write temp WAV; on `ImportError` or runtime failure use `afftdn=nf=-25` in FFmpeg) → `acompressor` (gentle defaults, e.g. `threshold=-18dB:ratio=3`) → two-pass `loudnorm=I=-14:TP=-1.5:LRA=11` (pass 1: `loudnorm=...:print_format=json` parsed from stderr; pass 2: apply measured `measured_I`, `measured_LRA`, `measured_TP`, `measured_thresh`, `offset`) → `afade=t=in:st=0:d=0.025,afade=t=out:st={dur-0.025}:d=0.025`. (C) For each `SfxCue`, load `sfx_dir / f"{cue.kind}.wav"` (or `.mp3` if only that exists — prefer `.wav` in tests), adelay/atrim to `cue.at_sec`, volume `cue.gain_db`. (D) Mix: `amix=inputs=N:normalize=0` then `alimiter=limit=-1.5dB`. **Never** add music. Output mono or stereo WAV at `out_wav`. |
| 3.6 | **`concat_av_segments(segment_paths, out_path) -> Path`:** FFmpeg `filter_complex` with `concat=n={N}:v=1:a=1[outv][outa]`; map outputs; re-encode. **Never** use `-f concat -c copy`. |
| 3.7 | Export public functions in `__all__`; keep subprocess helpers private. |

**Preserved invariants:** Functions are pure regarding manifest state; no writes outside `cache_dir`, explicit `out_path` args, and temp dirs. Idempotent cache: same source bytes + version → same proxy path.

**Negative / out-of-order cases:**

- Missing ffprobe/ffmpeg on PATH → `MediaPrepError` with actionable message (CLI `prep` exits 1).
- `start < 0` or `end <= start` in trim → `ValueError` before FFmpeg.
- Unknown `SfxCue.kind` file missing in `sfx_dir` → skip cue with warning or `MediaPrepError` *(implementer: raise `MediaPrepError` — fail fast in tests)*.
- Empty `segment_paths` in concat → `ValueError`.
- FFmpeg non-zero exit → attach stderr tail in exception.
- HDR source on FFmpeg without `zscale` → fallback path still yields playable SDR proxy (test mocks `_ffmpeg_has_filter`).

### Step 4 — `src/reel_factory/cli.py` (additive)

| Order | Action |
|------|--------|
| 4.1 | Register `prep` command on existing `app` Typer instance. |
| 4.2 | Options: `--input` (file or directory, required), `--cache-dir` (default `.cache/proxies`), optional `--target-height` (int, default omitted = no upscale per clarifying default). |
| 4.3 | For each discovered media file: `probe_media` → `normalize_to_proxy` → collect rows; print Rich `Table` columns: `Path`, `WxH`, `FPS`, `HDR`, `Duration`, `Proxy`. |
| 4.4 | **Preserved invariants:** Existing `doctor` and `validate` commands and exit semantics unchanged. |

### Step 5 — `tests/test_media_prep.py` (new)

| Order | Action |
|------|--------|
| 5.1 | `conftest.py` (new or shared): fixtures `ffmpeg_bin`, `synthetic_av_clip(tmp_path, fps, duration, hdr_tags=False)` using `ffmpeg -f lavfi -i testsrc2=size=320x240:rate=... -f lavfi -i sine=frequency=1000:duration=...` and appropriate `-t`. |
| 5.2 | Implement one test class or module sections mapping 1:1 to traceability table above; use `unittest.mock.patch` on `subprocess.run` only where needed to assert cache short-circuit or zscale fallback. |
| 5.3 | LUFS assertion: run measurement subprocess in test helper `_integrated_lufs(path) -> float`. |
| 5.4 | Add `test_no_drawtext_in_filter_graphs` scanning string literals in `media_prep` module source. |

## 5. Verification, Risks & Rollback

### Verification

From repository root (matches `.agent-factory.yml` `test_command` and `.github/workflows/ci.yml`):

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_media_prep.py -q
uv run pytest -q
```

Optional manual smoke (requires local FFmpeg):

```bash
uv run reel prep --input /path/to/clip.mp4
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **RF-01 not merged** | Rebase onto RF-01 branch before coding; schema/cli additions are additive only. |
| **Auth / authorization** | Local subprocess only; no secrets or remote URLs. |
| **CI missing FFmpeg** | Workflows are protected; document reliance on runner image; if CI fails, follow-up PR adds `apt` step (human unblocks workflows). |
| **FFmpeg filter variance** | Probe `_ffmpeg_has_filter("zscale")` at runtime; HDR fallback branch covered in tests via mock. |
| **External timeouts** | Subprocess timeouts; fail with `MediaPrepError` instead of hanging job. |
| **Optional `deepfilternet-slim`** | Try/except import and runtime fallback to `afftdn`; CI does not install extra. |
| **Backward compatibility** | New module and CLI subcommand only; RF-01 JSON schemas unchanged if `SourceClipInfo` fields are additive with defaults. |
| **Cache invalidation** | `PROXY_NORM_VERSION` in hash; bump constant when filter graph changes. |
| **Loudness measurement flake** | Wide ±1.5 LUFS band; use same sample rate (48 kHz) across fixtures. |

### Rollback

Revert the implementation PR on `main`. Delete `.cache/proxies/` locally if desired. No database or hosted state. Removing `media_prep.py` and reverting `pyproject.toml` / CLI additions restores prior behavior; proxies on disk are orphan files and safe to delete.