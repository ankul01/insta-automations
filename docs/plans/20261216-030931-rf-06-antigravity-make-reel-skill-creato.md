---
plan_id: 20261216-030931-rf-06-antigravity-make-reel-skill-creato
status: draft
created_at: 2026-12-16T03:09:31Z
---

> **Human Review Required:** This document is a draft technical plan. Review assumptions, acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-06: Antigravity `/make-reel` Skill, Creator Mode Rules & One-Shot Mac Laptop Setup

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- How should the agent pick `reel-id` / `<slug>` when the creator does not name one? *(Recommended default: derive a lowercase slug from the newest `Raw/` video basename plus a short date stamp, e.g. `bedtime-routine-20261216`, sanitizing to `[a-z0-9-]` only.)*
- When the creator asks for preview changes (text, clip, or vibe), should the agent re-run the full pipeline from `analyze`, or only edit `work/<slug>/reel_manifest.json` and re-`validate` / re-`render`? *(Recommended default: incremental—reuse existing `analysis.json` and `Broll/index.json` unless they explicitly ask to re-scan footage or add new `Raw/` clips.)*
- What exact phrase should opt into technical output (JSON, CLI logs, validator tables)? *(Recommended default: only show debug material when the user says **"debug"** or **"show technical details"**; otherwise summarize outcomes in plain English.)*
- Default language for `Export/<slug>_instagram_post.txt` captions and on-screen cards? *(Recommended default: Hinglish voice (Roman Hindi + English) matching `examples/reel2_golden_manifest.json` tone, with Devanagari keywords preserved in `Broll/index.json` only.)*

### Assumptions

- **Integration base:** Wave-1 coding lands on a branch that already includes RF-01 (`reel doctor`, `reel validate`, `examples/reel2_golden_manifest.json`, Typer app `reel = "reel_factory.cli:app"`) plus merged RF-02–RF-05 CLI subcommands referenced by the skill: `analyze`, `broll-prep`, and `render` (with `--mode` `preview` | `final`). Current `main` snapshot is bootstrap-only (`pyproject.toml` with `name = "app"`, `tests/test_smoke.py` only); RF-06 tests fail until that engine stack exists.
- **Tooling:** `uv sync --group dev` and `uv run pytest` / `uv run ruff check .` per `.agent-factory.yml` (`test_command`) and `.github/workflows/ci.yml` (Python 3.12, no workflow edits).
- **Typer introspection in tests:** `from reel_factory.cli import app` and collect subcommand names via Typer’s `app.registered_commands` (each entry’s `.name`), matching RF-01’s `cli.py` pattern.
- **Paths are repo-relative to cwd:** `Raw/`, `Broll/`, `Broll/index.json`, `Style/style-guide.md`, `work/<slug>/`, `work/_broll_sheets/*.jpg`, `work/<slug>/qa_ig_mask.jpg`, `Export/`, `assets/sfx/`, `.cache/models/face_landmarker.task`—as specified in RF-06; `work/` is gitignored per RF-01 plan.
- **Antigravity artifacts:** `.agents/rules/creator-mode.md` and `.agents/skills/make-reel/SKILL.md` follow Cursor-style skill/rule conventions: YAML frontmatter between `---` delimiters, body markdown instructions for the agent.
- **`setup_laptop.sh`:** macOS-oriented; uses `brew`, `open`, and Apple-Silicon detection (`uname -m`) for `uv sync --extra mac` vs plain `uv sync`. Face-model download reuses the same URL/helper as the RF-03 analyzer (single shared function preferred over duplicating URLs in the shell script).
- **No new runtime Python dependencies** for packaging tests unless needed; prefer stdlib `re`, `pathlib`, and `subprocess` in `tests/test_packaging.py` (no PyYAML required—frontmatter assertions can use line-anchored regex).

## 2. Scope and Non-Goals

- **In Scope:**
  - **`GEMINI.md`** — always-on workspace invariants (protect `Raw/` and `Broll/`, mandatory `validate` before render, QA inspection of `qa_ig_mask.jpg` before preview, creator-friendly tone, debug gated).
  - **`.agents/rules/creator-mode.md`** — YAML frontmatter + creator UX rule (concise confirmations, macOS `open` / Finder behaviors, no jargon).
  - **`.agents/skills/make-reel/SKILL.md`** — YAML `name: make-reel` and full eight-step turnkey flow using only `uv run reel …` commands listed in RF-06 (no external API keys).
  - **`Style/style-guide.md`** — default parenting aesthetic (`#111114`, `#F5F0E6`, `#B8292F`, flash ≤6 words, rewind budget, `-14 LUFS` voice-first, no BGM, CTA over motion).
  - **`scripts/setup_laptop.sh`** — executable, idempotent macOS bootstrap (Homebrew hint, `ffmpeg` + `uv`, `uv sync`, model + SFX bootstrap, `reel doctor`, success message).
  - **`HOW_TO_USE.md`** — ≤15 lines, non-technical 3-step cheat sheet.
  - **`tests/test_packaging.py`** — packaging acceptance suite from RF-06 (file presence, frontmatter, CLI cross-check, shell syntax, golden `validate`).
- **Non-Goals:**
  - Implementing or changing `analyze`, `broll-prep`, `render`, validator rules, or renderer internals (owned by RF-01–RF-05).
  - Modifying **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Cloud deploy, API keys, or non–Antigravity IDE configuration.
  - Windows/Linux creator UX polish beyond a clear “macOS only” message in `setup_laptop.sh`.
  - Replacing `tests/test_smoke.py` unless pytest collection conflicts; packaging tests are additive.

## 3. Acceptance Criteria

1. **Given** a checkout with RF-01–RF-05 engine code present, **when** `uv run pytest tests/test_packaging.py`, **then** all tests pass.
2. **Given** the paths in RF-06, **when** packaging tests run, **then** `GEMINI.md`, `.agents/rules/creator-mode.md`, `.agents/skills/make-reel/SKILL.md`, `Style/style-guide.md`, `HOW_TO_USE.md`, and `scripts/setup_laptop.sh` exist and have non-zero size.
3. **Given** `.agents/skills/make-reel/SKILL.md`, **when** frontmatter is parsed, **then** `name: make-reel` and a non-empty `description:` are present.
4. **Given** `SKILL.md` body, **when** every `uv run reel <subcommand>` token is extracted (unique command names only), **then** each name exists in `src/reel_factory/cli.py`’s Typer `app.registered_commands` (expected set: `analyze`, `broll-prep`, `validate`, `render`).
5. **Given** `scripts/setup_laptop.sh`, **when** `bash -n scripts/setup_laptop.sh` runs, **then** exit code is 0.
6. **Given** `examples/reel2_golden_manifest.json` and RF-01 companion fixtures, **when** `uv run reel validate --manifest examples/reel2_golden_manifest.json --analysis examples/reel2_sample_analysis.json --broll-index examples/reel2_broll_index.json`, **then** exit code is 0.
7. **Given** the repo root, **when** `uv run ruff check .`, **then** exit code is 0.

### Requirement traceability (Deliverables → implementation → tests)

| RF-06 deliverable | Primary file(s) | `tests/test_packaging.py` coverage |
|-------------------|-----------------|-------------------------------------|
| D1 `GEMINI.md` invariants | `GEMINI.md` | `test_gemini_md_exists_and_nonempty`, content smoke (keywords: `Raw/`, `validate`, `qa_ig_mask`) |
| D2 Creator mode rules | `.agents/rules/creator-mode.md` | `test_creator_mode_rule_exists`, `test_creator_mode_has_description_frontmatter` |
| D3 `/make-reel` skill | `.agents/skills/make-reel/SKILL.md` | `test_make_reel_skill_frontmatter`, `test_skill_subcommands_registered_in_cli`, flow step strings present |
| D4 Style guide | `Style/style-guide.md` | `test_style_guide_exists`, hex tokens `#111114`, `#F5F0E6`, `#B8292F` |
| D5 `setup_laptop.sh` | `scripts/setup_laptop.sh` | `test_setup_script_exists_executable_bit`, `test_setup_script_bash_n_syntax` |
| D6 `HOW_TO_USE.md` | `HOW_TO_USE.md` | `test_how_to_use_line_count_max_15`, `test_how_to_use_no_uv_or_ffmpeg_tokens` |
| AC golden validate | `examples/reel2_golden_manifest.json` | `test_golden_manifest_validates_cleanly` (subprocess) |
| Constraint: zero jargon in skill | `SKILL.md` | `test_skill_does_not_instruct_showing_tracebacks` (grep for "traceback", "JSON stdout", etc.) |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

**Prerequisite:** Rebase onto `main` (or integration branch) containing `src/reel_factory/cli.py` with all subcommands the skill invokes. Do not register stub commands solely to satisfy packaging tests.

### Step 1 — `GEMINI.md` (new file, repo root)

Add always-on invariants for Antigravity workspace:

- Never delete, rename, or overwrite user content under `Raw/` or `Broll/` (read-only for agent; new derived data goes under `work/` and `Export/` only).
- Before any `uv run reel render`, always run `uv run reel validate` on `work/<slug>/reel_manifest.json` with the matching `work/<slug>/analysis.json` and `Broll/index.json`.
- After preview render, visually inspect `work/<slug>/qa_ig_mask.jpg` (multimodal); do not present the preview to the creator until QA passes or one silent fix-and-re-render attempt is complete.
- Default communication: warm, plain English; hide CLI tables, JSON manifests, Python tracebacks, and FFmpeg unless the user requests debug.
- Prefer `/make-reel` skill when the user wants a reel end-to-end.

**Preserved invariants:** Does not change Python package layout or CLI behavior—documentation only.

### Step 2 — `.agents/rules/creator-mode.md` (new)

YAML frontmatter (minimum):

```yaml
---
description: Friendly creator-facing tone, macOS preview/Finder helpers, and short confirmations for reel workflow.
globs: "**/*"
alwaysApply: true
---
```

Body rules (bullet list):

- Max 1–2 short sentences per confirmation question.
- On macOS, after preview: run `open "work/<slug>/<slug>_preview.mp4"` (shell) when presenting the preview.
- On export approval: `open Export` to reveal upload kit in Finder.
- Never lead with technical vocabulary; translate outcomes (“I tightened the text so it clears the Instagram buttons”).
- Refer to `GEMINI.md` invariants for guardrails.

**Negative cases:** On non-macOS, skip `open` / Finder steps and tell the user where files live in plain language.

### Step 3 — `.agents/skills/make-reel/SKILL.md` (new)

Frontmatter:

```yaml
---
name: make-reel
description: Turn Raw footage and a concept into a validated Instagram reel preview and export kit using local uv reel commands—no API keys, creator-friendly language only.
---
```

Instruction body — implement the eight numbered steps from RF-06 verbatim in behavior (paraphrase allowed in prose, not in command lines):

| Step | Action | CLI / artifacts |
|------|--------|-----------------|
| 1 | Newest `Raw/` video + `Raw/concept.txt`; if missing concept, ask exactly one question: *"What is this reel about, and what vibe do you want?"* | — |
| 2 | Analysis + b-roll sheet prep | `uv run reel analyze --raw Raw --reel-id <slug>`, `uv run reel broll-prep` |
| 3 | For each new `work/_broll_sheets/*.jpg`, multimodal tag → update `Broll/index.json` (English, Hinglish, Devanagari keywords + best action window) | `Broll/index.json` schema per `BrollIndex` in RF-01 `schema.py` |
| 4 | Author manifest | Read `Style/style-guide.md`, `examples/reel2_golden_manifest.json`, `work/<slug>/analysis.json`, `Broll/index.json` → write `work/<slug>/reel_manifest.json` |
| 5 | Validate; on errors fix manifest silently, max 2 retries | `uv run reel validate` with paths to manifest, analysis, `--broll-index Broll/index.json` |
| 6 | Preview render + QA mask | `uv run reel render --mode preview`; inspect `work/<slug>/qa_ig_mask.jpg`; one silent adjust + re-render if text hits red UI mask or speaker face |
| 7 | Present preview | `open` preview on macOS; plain summary + ask: *"Your preview is open! Tell me if you want any text or clip changed, or say 'Export final' to create your upload kit."* |
| 8 | Final export | On approval: `uv run reel render --mode final`, write `Export/<slug>_instagram_post.txt` (hook, hashtags, single-keyword comment-to-DM CTA, pinned comment), `open Export`, 3-bullet “Ready to Upload” summary |

Explicit skill constraints:

- Do not print raw `reel_manifest.json` or validator JSON unless debug requested.
- Slug directory: `work/<slug>/` outputs include `analysis.json`, `reel_manifest.json`, `qa_ig_mask.jpg`, `<slug>_preview.mp4` / final mp4 per RF-04/05 contracts.

**Preserved invariants:** `reel validate` exit codes unchanged (0 = no errors, 1 = errors). `Raw/` and `Broll/` never modified in place.

**Negative / out-of-order cases:**

- Missing `Raw/` video: stop and ask user to drop a clip in `Raw/`.
- `validate` still failing after 2 silent retries: apologize in plain English and ask what to change (do not dump issue table).
- User says “Export final” without preview QA pass: still require one preview render + mask check in the same session unless they explicitly say they already approved the open preview.
- Upstream `render`/`analyze` non-zero exit: convert to one friendly sentence + offer retry; no traceback.

### Step 4 — `Style/style-guide.md` (new under `Style/`)

Structured markdown sections: Colors, Typography/Cards, Pacing/Rewinds, Audio, CTA/Outro, B-roll usage.

Lock values from RF-06:

- Flash cards: background `#111114`, max 6 words.
- Info cards: `#F5F0E6`.
- Hook pill: `#B8292F`.
- Max 2–3 rewinds, never mid-word (align with `ERR_REWIND_BUDGET` / word overlap from RF-01).
- Audio: voice-first target `-14 LUFS`, no background music.
- CTA: moving footage underneath; match `framing_mode` / safe zones from golden example.

Ensure `Style/` directory exists (`.gitkeep` from RF-01 if needed).

### Step 5 — `scripts/setup_laptop.sh` (new, `chmod +x`)

Idempotent bash script with `set -euo pipefail` where compatible:

1. If not Darwin, print one-line message and exit 1.
2. If `brew` missing, print one-line install URL hint and exit 1.
3. `brew list ffmpeg` or `brew install ffmpeg`; same for `uv` (or `brew install uv` per current Homebrew formula name).
4. `cd` to repo root (resolve script dir → parent).
5. If `uname -m` is `arm64`, `uv sync --extra mac`; else `uv sync` (per RF-06).
6. Ensure `.cache/models/face_landmarker.task` — delegate to `uv run python -c '…'` calling shared RF-03 `ensure_face_landmarker_model()` if present; otherwise `curl -L` to the URL defined alongside analyzer code (do not invent a new URL constant in shell).
7. If `assets/sfx/` has no `whoosh.wav` / `pop.wav`, generate minimal placeholders (ffmpeg `sine`/`anoisesrc` or copy from RF-02 test fixtures) — short, low volume.
8. `uv run reel doctor`; on success print green “Ready! Open this folder in Antigravity IDE and type /make-reel”.

**Risks:** `curl` model download timeout — retry once; `brew` network failures — print actionable message.

### Step 6 — `HOW_TO_USE.md` (new, ≤15 lines)

Three steps only, e.g.: (1) run setup script once, (2) put clip + optional concept in `Raw/`, (3) open folder in Antigravity and type `/make-reel`. No jargon (`uv`, `ffmpeg`, `JSON` forbidden).

### Step 7 — `tests/test_packaging.py` (new)

Implement tests mapped in §3 traceability table:

- Use `pathlib.Path` repo root (`Path(__file__).resolve().parents[1]`).
- `test_skill_subcommands_registered_in_cli`: regex `uv run reel ([a-z][a-z0-9-]*)` on skill body; import `app` from `reel_factory.cli`; compare sets.
- `test_setup_script_bash_n_syntax`: `subprocess.run(["bash", "-n", path], check=True)`.
- `test_golden_manifest_validates_cleanly`: subprocess `uv run reel validate …` with RF-01 example paths; `check=True` or assert returncode == 0.
- Optional: assert `HOW_TO_USE.md` `read_text().splitlines()` length ≤ 15.

Keep tests offline aside from golden validate subprocess (no network).

**Existing exports to preserve:** If `tests/test_smoke.py` remains, keep `test_smoke` or merge into packaging module without reducing CI below one passing test file.

### Step 8 — `Export/<slug>_instagram_post.txt` format (documented in skill, not committed)

Template in `SKILL.md` for the agent to write at export time:

1. Hook caption (1–2 lines).
2. Hashtag block.
3. Single-keyword “Comment \<KEYWORD\> to get …” CTA.
4. Pinned comment line.

No schema file required in RF-06.

## 5. Verification, Risks & Rollback

### Verification

Run from repository root after RF-01–RF-05 integration:

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/test_packaging.py -q
bash -n scripts/setup_laptop.sh
uv run reel validate \
  --manifest examples/reel2_golden_manifest.json \
  --analysis examples/reel2_sample_analysis.json \
  --broll-index examples/reel2_broll_index.json
```

Manual macOS smoke (post-merge): `./scripts/setup_laptop.sh`, open repo in Antigravity, invoke `/make-reel` with sample `Raw/` clip—confirm preview `open` and Finder on `Export/`.

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **AuthZ / data** — Skill instructs agent not to mutate `Raw/`/`Broll/`; mistaken deletes | Hard rules in `GEMINI.md` + creator rule; engine writes only under `work/`/`Export/` |
| **Backward compatibility** — Packaging tests fail on bootstrap `main` | Document RF-01–RF-05 merge prerequisite; CI on RF-06 PR runs after stacking on engine branch |
| **CLI drift** — Skill cites subcommand not in `cli.py` | `test_skill_subcommands_registered_in_cli` fails PR until CLI updated |
| **External timeout** — Model download in setup | Single retry, clear message; optional skip if model already present |
| **Schema / migration** — `Broll/index.json` shape vs `BrollIndex` | Skill step 3: only append/update clip entries; do not change `schema_version` |
| **Auth** — None for local reel CLI | N/A |
| **macOS-only `open`** | Rule documents non-mac fallback text |

**Preserved invariants (engine):** `reel validate` severity exit codes; golden manifest remains valid; no changes to validator codes.

**Negative cases:** Stale `work/<slug>` from prior run — skill should reuse slug folder when user continues same reel; new slug when new concept/clip set.

### Rollback

- Documentation-only files: revert PR commit; no runtime impact.
- If `setup_laptop.sh` breaks local env: users re-run after fix; `uv sync` is idempotent; no DB migrations.
- Zero-downtime: local-first; no deploy step (`deploy_mode: local`).