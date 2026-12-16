---
plan_id: 20261216-030549-rf-02-media-proxy-normalizer-voice-first
status: draft
created_at: 2026-12-16T03:05:49Z
revised_at: 2026-12-16T03:17:38Z
---

> **Human Review Required:** Draft technical plan. Approve or send `/revise` feedback before implementation.

# RF-02: Media Proxy Normalizer & Voice-First Audio Engine

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- None

### Assumptions

- **RF-01 layout on the integration branch:** `src/reel_factory/` exists with `cli.py` (`typer` app, console script `reel = "reel_factory.cli:app"`), `schema.py` (including `SfxCue`), Hatchling src layout, and `uv sync --group dev` installing runtime + dev groups per RF-01 plan. Current `main` snapshot may still be bootstrap-only; the coding agent rebases onto merged RF-01 or lands RF-01 first before RF-02 code.
- **Portrait / landscape upscale (`target_short_edge`):** `normalize_to_proxy(..., target_short_edge: int | None = None)` upscales with Lanczos + `unsharp` only when the caller passes `target_short_edge` explicitly (e.g. `1080`). Default `None` preserves source dimensions after CFR/BT.709 proxy normalization. Scale + unsharp run **after** HDR tone-mapping, never before.
- **`reel prep --input` discovery:** If `--input` is a directory, collect media files **one level deep** (no deep recursion). Accept `.mp4`, `.mov`, `.MOV`, `.m4v`; skip other extensions with a Rich yellow warning. Exit `0` if at least one file normalized successfully; exit `1` if no inputs found or every file failed.
- **Proxy cache invalidation:** Cache digest includes `PROXY_NORM_VERSION` and the effective `target_short_edge` value (stream-hashed source in 1 MiB chunks, atomic `.tmp.mp4` + `os.replace`); never reuse a proxy whose key omits either salt.
- **Custom denoise hook failures:** If an injected `_denoise_voice` implementation raises at runtime, log a Rich warning and fall back to FFmpeg `afftdn=nf=-25`, same as the default hook.
- **Subprocess I/O:** FFmpeg/ffprobe invoked via `subprocess.run` with argument lists (no shell), `check=False`, captured stderr; per-invocation timeouts (**300s** normalize, **120s** trim/audio, **60s** probe).
- **`SourceClipInfo` in `schema.py`:** RF-02 adds probe fields additively without breaking RF-01 JSON fixtures.
- **`SfxCue` import:** `master_voice_audio` accepts `list[SfxCue]` from `reel_factory.schema`.
- **CI FFmpeg:** Tests **must not** `pytest.skip` when `ffmpeg`/`ffprobe` are missing — `conftest.py` session-scoped autouse (or module import) asserts both are on `PATH` and fails collection with an explicit error so CI cannot pass with zero media tests executed.
- **`numpy` / `soundfile`:** In `[project] dependencies`. **`[project.optional-dependencies] media = []`** remains empty for RF-02 (no `deepfilternet-slim` pin — it breaks universal lock resolution). Denoise is an injectable `_denoise_voice()` hook defaulting to FFmpeg `afftdn=nf=-25`; optional third-party plugins are out of scope and tested only via mocks.
- **No `drawtext`:** No FFmpeg filter graph uses `drawtext`.

## 2. Scope and Non-Goals

- **In Scope:**
  - `src/reel_factory/media_prep.py`: `probe_media`, `normalize_to_proxy`, `prep_speaker_av`, `master_voice_audio`, `concat_av_segments`, plus injectable `_denoise_voice()`.
  - `pyproject.toml`: `numpy>=1.26`, `soundfile>=0.12` in runtime deps; **`media` optional extra stays `[]`**.
  - Additive `SourceClipInfo` fields; `reel prep --input`; `tests/test_media_prep.py` + `tests/conftest.py` (FFmpeg required, synthetic clips only).

- **Non-Goals:**
  - Pinning or installing `deepfilternet-slim` in `pyproject.toml` or CI.
  - `colorspace=all=bt709` filter on unknown/HDR-tagged inputs; `tonemap` without `zscale`/`gbrpf32le`.
  - Workflow changes, background music, `drawtext`.

## 3. Acceptance Criteria

1. **Given** synthetic SDR and HDR-tagged clips, **when** `probe_media` runs, **then** `SourceClipInfo` matches duration (±0.05s), resolution, fps (±0.1), and `is_hdr` iff `color_transfer` ∈ `{"arib-std-b67", "smpte2084"}`.
2. **Given** synthetic MP4 (including audio-less b-roll), **when** `normalize_to_proxy` runs, **then** output is `30fps` CFR, `yuv420p`, explicit BT.709 container/stream metadata, **48 kHz stereo** audio (silent `anullsrc` if source had no audio); cache hit on second call with no re-encode; digest uses streaming `hashlib.file_digest` and includes `PROXY_NORM_VERSION` + `target_short_edge`; final file written via temp `.tmp.mp4` + `os.replace`.
3. **Given** portrait `464×832` with `target_short_edge=1080`, **when** normalized, **then** output is `1080×1920` (`scale=1080:-2`); landscape short edge scales with `scale=-2:1080`; **scale + unsharp run only after** HDR tone-map (never before).
4. **Given** proxy + trim window, **when** `prep_speaker_av` runs with `trim`/`atrim` + `setpts`/`asetpts=PTS-STARTPTS`, **then** `|video_duration - audio_duration| <= 0.04s`.
5. **Given** narration ≥ **3.0s** and optional SFX, **when** `master_voice_audio` runs, **then** integrated loudness **−14 ± 1.5 LUFS**; output **48 kHz stereo**; `alimiter=limit=0.841:level=false`; empty `sfx_cues` skips `amix` but still applies limiter; `_denoise_voice` default uses `afftdn`; mock injection test proves hook swap.
6. **Given** three segments (including one from audio-less source normalized with silent track), **when** `concat_av_segments` runs, **then** total duration within 0.05s of sum; `setsar=1` on video; audio format matches across inputs.
7. **Given** `uv run pytest tests/test_media_prep.py` and `uv run ruff check .`, **then** exit **0** offline; **missing `ffmpeg` causes test failure**, not skip.
8. **Given** `reel prep --input`, **then** Rich table includes specs and proxy path; CLI uses `--target-short-edge` (not `--target-height`).

### Requirement traceability (Deliverables → tests)

| RF-02 deliverable | Implementation anchor | Minimum test coverage |
|-------------------|----------------------|------------------------|
| `probe_media` | `probe_media` | SDR + HDR metadata; invalid path |
| `normalize_to_proxy` | `normalize_to_proxy` | Cache stream-hash + atomic write; audio-less → silent stereo; portrait/landscape scale; HDR+zscale vs HDR-no-zscale fallback flags only |
| `prep_speaker_av` | `prep_speaker_av` | Filter-graph trim; A/V lock ≤ 0.04s |
| `master_voice_audio` | `master_voice_audio`, `_denoise_voice` | LUFS ≥3s fixture; limiter `0.841`; no-SFX path; mock denoise hook |
| `concat_av_segments` | `concat_av_segments` | 3 clips; `setsar=1` |
| `reel prep` | `cli.prep` | `--target-short-edge`; Rich table |
| `pyproject` | `pyproject.toml` | `uv sync` without optional media pins |
| No `drawtext` | filter strings | grep/static test |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

### Step 1 — `pyproject.toml` (additive)

| Order | Action |
|------|--------|
| 1.1 | Append `numpy>=1.26`, `soundfile>=0.12` to `[project] dependencies`. |
| 1.2 | Keep **`[project.optional-dependencies] media = []`** (empty list / placeholder comment only). **Do not** add `deepfilternet-slim` or any version pin that breaks `uv lock`. |
| 1.3 | Preserve RF-01 build-system, scripts, ruff, pytest blocks. |

### Step 2 — `src/reel_factory/schema.py` (additive)

Unchanged from prior plan: extend `SourceClipInfo` with `width`, `height`, `fps`, `color_transfer`, `is_hdr` (defaults preserve RF-01 JSON).

### Step 3 — `src/reel_factory/media_prep.py` (new)

| Order | Action |
|------|--------|
| 3.1 | Constants: `PROXY_NORM_VERSION = "rf02-v1"`, `HDR_TRANSFERS`, `LIP_SYNC_MAX_DELTA_SEC = 0.04`, `PROXY_AUDIO_RATE = 48000`, `PROXY_AUDIO_CHANNELS = 2`, `ALIMITER_LINEAR = 0.841` (−1.5 dBFS). |
| 3.2 | **`_proxy_cache_key(src, target_short_edge: int \| None) -> str`:** `hashlib.file_digest(open(src,"rb"), "sha256", chunk_size=1_048_576)` then update digest with `PROXY_NORM_VERSION` and `repr(target_short_edge)` (e.g. `digest.update(...)` on a single hasher after file digest, or hash the hex + salt). Final path: `cache_dir / f"{hexdigest}.mp4"`. |
| 3.3 | **`probe_media`:** unchanged ffprobe JSON parsing. |
| 3.4 | **`normalize_to_proxy(src, cache_dir=Path(".cache/proxies"), target_short_edge: int \| None = None) -> Path`:** If cache final exists, return it. Else encode to **`cache_dir / f"{digest}.tmp.mp4"`**, then **`os.replace(tmp, final)`** on success; delete `.tmp.mp4` on failure. **Video filter order:** (1) HDR only if `is_hdr` **and** `_ffmpeg_has_filter("zscale")`: exact chain `zscale=t=linear:npl=100,format=gbrpf32le,tonemap=hable,zscale=p=bt709:t=bt709:m=bt709:r=tv,format=yuv420p`; (2) else (SDR or HDR without zscale): **`format=yuv420p`** only — **never** `tonemap` without `zscale`/`gbrpf32le`, **never** `colorspace=all=bt709`; (3) `fps=30`; (4) if `target_short_edge` set and `min(width,height) < target_short_edge`: portrait (`height > width`) → `scale={target_short_edge}:-2:flags=lanczos`, else `scale=-2:{target_short_edge}:flags=lanczos`, then `unsharp=5:5:0.45:5:5:0.0`; (5) `setsar=1`. **Encoder output flags:** `-pix_fmt yuv420p -color_primaries bt709 -color_trc bt709 -colorspace bt709`. **Audio:** if source has audio → resample to `-ar 48000 -ac 2` AAC; if no audio → `-f lavfi -i anullsrc=channel_layout=stereo:sample_rate=48000` muxed for full duration (`-shortest`). `libx264`, no `drawtext`. |
| 3.5 | **`prep_speaker_av`:** One `-i proxy_path`; **`filter_complex`**: video `[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,fps=30,format=yuv420p,setsar=1[v]`; audio `[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a]`; map `[v]`/`[a]`; encode `libx264` + `aac`. Reject `end <= start`. |
| 3.6 | **`_denoise_voice(filter_chain_input_label) -> str`:** Module-level callable default: append `afftdn=nf=-25` to FFmpeg audio chain. Tests patch this hook to assert injection; no optional package import in RF-02. |
| 3.7 | **`master_voice_audio`:** Voice chain on `voice_wav`: `highpass=f=80` → `_denoise_voice(...)` → gentle `acompressor` → two-pass `loudnorm=I=-14:TP=-1.5:LRA=11` (parse pass-1 JSON from stderr) → **`aformat=sample_rates=48000:channel_layouts=stereo`** (force rate/channels after loudnorm’s internal high rate). **Micro-fades:** `fade_out_start = max(0.0, duration - 0.025)`; `fade_out_d = min(0.025, duration / 2)`; skip out-fade if `duration < 0.05`. **SFX:** for each cue, separate `-i sfx_dir/{kind}.wav`; per input `adelay={int(at_sec*1000)}:all=1,volume={gain_db}dB,aformat=sample_rates=48000:channel_layouts=stereo`. If `sfx_cues` non-empty: `amix=inputs=N+1:duration=first:normalize=0` (voice + SFX); if empty: voice only. Always end with **`alimiter=limit=0.841:level=false`**. Output WAV **48 kHz stereo**. No background music. |
| 3.8 | **`concat_av_segments`:** Per input, normalize streams: video `setsar=1,fps=30,format=yuv420p`; audio `aresample=48000,aformat=channel_layouts=stereo`; `concat=n=N:v=1:a=1`; re-encode. No concat demuxer copy. |

**Preserved invariants:** Idempotent cache; partial `.tmp.mp4` never returned as final cache hit.

**Negative cases:** HDR without `zscale` → warning + SDR tags only (no tonemap). FFmpeg missing → `MediaPrepError`. Empty concat → `ValueError`.

### Step 4 — `src/reel_factory/cli.py` (additive)

| Order | Action |
|------|--------|
| 4.1 | `prep` with `--input`, `--cache-dir`, optional **`--target-short-edge`** (int, default omitted). |
| 4.2 | Call `normalize_to_proxy(..., target_short_edge=...)`. |

### Step 5 — `tests/test_media_prep.py` + `conftest.py`

| Order | Action |
|------|--------|
| 5.1 | **`conftest.py`:** `pytest` hook or fixture that **`assert shutil.which("ffmpeg") and shutil.which("ffprobe")`** — no skip. |
| 5.2 | Fixtures: `synthetic_av_clip` (testsrc2 + sine); `synthetic_video_only` (no audio, for b-roll); **`narration_wav` duration ≥ 3.0s** for LUFS tests. |
| 5.3 | Tests: cache atomicity (tmp then final); `target_short_edge` portrait dimensions; `_denoise_voice` mock; `master_voice_audio` empty `sfx_cues`; HDR fallback without zscale (mock `_ffmpeg_has_filter`); grep no `drawtext`. |

## 5. Verification, Risks & Rollback

### Verification

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_media_prep.py -q
uv run pytest -q
```

Optional manual smoke (requires local FFmpeg):

```bash
uv run reel prep --input /path/to/clip.mp4
uv run reel prep --input /path/to/clip.mp4 --target-short-edge 1080
```

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **HDR mis-handling** | No `tonemap` without full zscale chain; explicit bt709 **encoder** flags on all paths. |
| **`colorspace` filter failures** | Banned on proxy path; `format=yuv420p` + metadata flags only for non-zscale HDR. |
| **Cache corruption** | `.tmp.mp4` + `os.replace`; stream hashing avoids loading whole file into RAM. |
| **`uv lock` breakage** | Empty `media` extra; denoise via hook + afftdn only. |
| **LUFS −inf on short clips** | Tests use ≥ 3.0s narration; afade clamped for short audio. |
| **CI without FFmpeg** | Fail loud in conftest (surfaces need for workflow ffmpeg install in follow-up). |
| **Wrong scale axis** | `target_short_edge` + portrait vs landscape branch. |

### Rollback

Revert implementation PR; delete `.cache/proxies/` locally. No hosted state.