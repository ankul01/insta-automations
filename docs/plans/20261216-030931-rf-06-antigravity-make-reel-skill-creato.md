---
plan_id: 20261216-030931-rf-06-antigravity-make-reel-skill-creato
status: draft
created_at: 2026-12-16T03:09:31Z
revised_at: 2026-12-17T04:05:08Z
---

> **Human Review Required:** This document is a draft technical plan. Review assumptions, acceptance criteria, and implementation steps before authorizing Wave-1 execution.

# RF-06: Antigravity `/make-reel` Skill, Creator Mode Rules & One-Shot Mac Laptop Setup

## 1. Clarifying Questions and Assumptions

### Clarifying Questions

- How should the agent pick `reel-id` / `<slug>` when the creator does not name one? *(Recommended default: derive a lowercase slug from the selected raw clip’s basename plus a short date stamp, e.g. `bedtime-routine-20261216`, sanitizing to `[a-z0-9-]` only.)*
- When the creator asks for preview changes (text, clip, or vibe), should the agent re-run the full pipeline from `analyze`, or only edit `work/<slug>/reel_manifest.json` and re-`validate` / re-`render`? *(Recommended default: incremental—reuse existing `analysis.json` and `Broll/index.json` unless they explicitly ask to re-scan footage or add new `Raw/` clips.)*
- What exact phrase should opt into technical output (JSON, CLI logs, validator tables)? *(Recommended default: only show debug material when the user says **"debug"** or **"show technical details"**; otherwise summarize outcomes in plain English.)*
- Default language for `Export/<slug>_instagram_post.txt` captions and on-screen cards? *(Recommended default: Hinglish voice (Roman Hindi + English) matching `examples/reel2_golden_manifest.json` tone, with Devanagari keywords preserved in `Broll/index.json` only.)*

### Assumptions

- **Integration base:** Wave-1 coding lands on a branch that already includes RF-01 through RF-05: `reel doctor`, `reel validate`, `examples/reel2_golden_manifest.json`, Typer app `reel = "reel_factory.cli:app"`, and CLI subcommands referenced by the skill: `analyze`, `broll-prep`, and `render` (with `--mode` `preview` | `final`). This plan declares **`depends_on_plan`: `20261216-030925-rf-05-automated-visual-qa-strip-instagra`**; packaging tests fail until that engine stack is integrated.
- **RF-03 analyze clip selection:** `uv run reel analyze --raw <dir>` picks the **longest** video in `<dir>`, not the newest file by mtime. The skill and `HOW_TO_USE.md` steer creators toward **one reel per subfolder** under `Raw/` so the intended clip is always longest in that folder.
- **Tooling:** `uv sync --group dev` and `uv run pytest` / `uv run ruff check .` per `.agent-factory.yml` (`test_command`) and `.github/workflows/ci.yml` (Python 3.12, no workflow edits).
- **Typer introspection in tests:** `from reel_factory.cli import app` and resolve subcommand names with `set(typer.main.get_command(app).commands.keys())`. Do **not** use `app.registered_commands` / `c.name`—bare `@app.command()` decorators (`doctor`, `validate`, `prep`, etc.) leave `c.name == None`.
- **Paths are repo-relative to cwd:** `Raw/`, `Broll/`, `Broll/index.json`, `Style/style-guide.md`, `work/<slug>/`, `work/_broll_sheets/*.jpg`, `work/<slug>/qa_ig_mask.jpg`, `work/<slug>/qa_report.json`, `Export/`, `assets/sfx/`, `.cache/models/face_landmarker.task`—as specified in RF-06; `work/` is gitignored per RF-01 plan.
- **Read-only media vs. B-roll index:** Raw footage and B-roll **video files** are never deleted, renamed, or overwritten: `Raw/**` and `Broll/*.{mp4,mov,MOV,m4v}` are strictly read-only. **`Broll/index.json`** is the sole exception under `Broll/`: the agent may append or update clip metadata entries atomically when tagging new sheets (step 3); do not change `schema_version` or rewrite unrelated entries. B-roll clips must come **only** from existing files in `Broll/`—never search the web or download external footage.
- **Social accounts read-only:** Instagram account **`@aarya.choudhary18`** and YouTube are strictly read-only references. Never post, like, follow, comment, or modify any social account on the creator’s behalf.
- **Editing standard precedence:** `GEMINI.md`, `Style/style-guide.md`, and `.agents/skills/make-reel/SKILL.md` form the repo-tracked editing standard. When `MASTER_PROMPT.md` exists at the repo root, honor it alongside (not instead of) those files for voice and creative direction.
- **Ending-card CTA handle:** **`@aarya.choudhary18`** is the mandatory default on-screen ending-card / outro handle in manifests unless the creator explicitly requests a different handle in-session.
- **Final export gate:** Do not run `render --mode final` until the creator explicitly approves the preview with **"approved"** or **"Export final"** (after preview QA pass in the same session, or after they confirm they already approved the open preview).
- **Antigravity artifacts:** `.agents/rules/creator-mode.md` and `.agents/skills/make-reel/SKILL.md` follow Cursor-style skill/rule conventions: YAML frontmatter between `---` delimiters, body markdown instructions for the agent. Creator rule includes `trigger: always_on` alongside `description:`.
- **`setup_laptop.sh`:** macOS-oriented; uses `brew`, `open`, and Apple-Silicon detection (`uname -m`) for `uv sync --extra mac || uv sync` on `arm64`. Prefer `command -v ffmpeg` / `command -v uv` before `brew install`. Face-model download reuses RF-03 `ensure_face_landmarker_model()` when present; otherwise atomic `curl -fsSL --retry 2 --max-time 120` to `.tmp` + `mv`. SFX placeholders generated via `ffmpeg` lavfi only when missing—no copy from RF-02 test fixtures.
- **Packaging tests:** Prefer stdlib `re`, `pathlib`, and `subprocess` for shell syntax checks; golden `validate` runs **in-process** via Typer `CliRunner().invoke(app, [...])`, not a nested `uv run` subprocess. Golden fixture paths must be built from `REPO_ROOT = Path(__file__).resolve().parents[1]` so `CliRunner` passes from any working directory. Optional dev dependency: `typer` (already pulled by `reel_factory`). No PyYAML for frontmatter—line-anchored regex only.
- **RF-05 preview QA exit code:** `uv run reel render --mode preview` may exit `1` when RF-05 visual QA detects a layout collision. That is an expected QA signal, not a generic crash—the agent reads `work/<slug>/qa_report.json` and `work/<slug>/qa_ig_mask.jpg` and performs a silent manifest/layout fix before re-validating and re-rendering.
- **Optional `--broll-index`:** When a reel uses no B-roll segments, `validate` and `render` invocations may omit `--broll-index Broll/index.json` per RF-01 CLI contract; the skill must document both the full-flag blocks (B-roll reels) and the no-B-roll omission.

## 2. Scope and Non-Goals

- **In Scope:**
  - **`GEMINI.md`** — always-on workspace invariants (protect raw media under `Raw/` and `Broll/` video files; allow atomic `Broll/index.json` updates; B-roll only from local `Broll/`—never search or download external clips; read-only social accounts; repo editing standard + `MASTER_PROMPT.md` precedence; mandatory `validate` before render; QA inspection of `qa_ig_mask.jpg` / `qa_report.json` before preview; explicit **"approved"** / **"Export final"** gate before final render; mandatory ending-card handle **`@aarya.choudhary18`**; creator-friendly tone; debug gated).
  - **`.agents/rules/creator-mode.md`** — YAML frontmatter (`description`, `trigger: always_on`) + creator UX rule (concise confirmations, macOS `open` / Finder behaviors, no jargon).
  - **`.agents/skills/make-reel/SKILL.md`** — YAML `name: make-reel`, full eight-step turnkey flow with **copy-pasteable** `uv run reel …` commands including all required flags when B-roll is used (no external API keys); documents no-B-roll flag omission, concept path `<raw-dir>/concept.txt`, RF-05 preview exit `1` handling, export approval gate, B-roll and social read-only invariants, and **`@aarya.choudhary18`** on ending cards.
  - **`Style/style-guide.md`** — default parenting aesthetic (`#111114`, `#F5F0E6`, `#B8292F`, flash ≤6 words, rewind budget, `-14 LUFS` voice-first, no BGM, CTA over motion); **mandatory default ending-card handle `@aarya.choudhary18`**.
  - **`scripts/setup_laptop.sh`** — executable, idempotent macOS bootstrap (Homebrew hint, `ffmpeg` + `uv`, resilient `uv sync`, atomic model + lavfi SFX bootstrap, `reel doctor`, success message).
  - **`HOW_TO_USE.md`** — ≤15 lines, non-technical 3-step cheat sheet (one reel per `Raw/<folder>`).
  - **`tests/test_packaging.py`** — packaging acceptance suite (file presence, frontmatter, CLI cross-check via `get_command`, shell syntax, golden `validate` via `CliRunner` with repo-root-relative fixture paths, creator-friendly error policy assertions).
- **Non-Goals:**
  - Implementing or changing `analyze`, `broll-prep`, `render`, validator rules, or renderer internals (owned by RF-01–RF-05).
  - Modifying **`.github/workflows/**`** or **`.agent-factory.yml`** (protected per `.agent-factory.yml`).
  - Cloud deploy, API keys, or non–Antigravity IDE configuration.
  - Windows/Linux creator UX polish beyond a clear “macOS only” message in `setup_laptop.sh`.
  - Packaging tests are additive alongside existing pytest modules; do not weaken CI coverage.
  - Searching for, downloading, or posting to Instagram, YouTube, or any external platform.

## 3. Acceptance Criteria

1. **Given** a checkout with RF-01–RF-05 engine code present, **when** `uv run pytest tests/test_packaging.py`, **then** all tests pass.
2. **Given** the paths in RF-06, **when** packaging tests run, **then** `GEMINI.md`, `.agents/rules/creator-mode.md`, `.agents/skills/make-reel/SKILL.md`, `Style/style-guide.md`, `HOW_TO_USE.md`, and `scripts/setup_laptop.sh` exist and have non-zero size.
3. **Given** `.agents/skills/make-reel/SKILL.md`, **when** frontmatter is parsed, **then** `name: make-reel` and a non-empty `description:` are present.
4. **Given** `SKILL.md` body, **when** every `uv run reel <subcommand>` token is extracted (unique command names only), **then** each name exists in `set(typer.main.get_command(app).commands.keys())` for `app` from `reel_factory.cli` (expected set includes at least: `analyze`, `broll-prep`, `validate`, `render`; skill may also reference `doctor` only in setup docs, not in the eight-step table).
5. **Given** `scripts/setup_laptop.sh`, **when** `bash -n scripts/setup_laptop.sh` runs, **then** exit code is 0.
6. **Given** `examples/reel2_golden_manifest.json` and RF-01 companion fixtures, **when** `test_golden_manifest_validates_cleanly` invokes `CliRunner` with manifest/analysis/broll-index paths resolved under `Path(__file__).resolve().parents[1]`, **then** `result.exit_code == 0` regardless of pytest’s current working directory.
7. **Given** the repo root, **when** `uv run ruff check .`, **then** exit code is 0.
8. **Given** `GEMINI.md`, `Style/style-guide.md`, and `SKILL.md`, **when** packaging content smoke tests run, **then** each document documents **`@aarya.choudhary18`** as the default ending-card handle, and `GEMINI.md` + `SKILL.md` state that B-roll comes only from local `Broll/` (no external search/download) and that Instagram/YouTube are read-only.
9. **Given** `GEMINI.md` and `SKILL.md`, **when** content smoke tests run, **then** both require explicit creator **"approved"** or **"Export final"** before `render --mode final`, and describe `GEMINI.md` + `Style/style-guide.md` + `SKILL.md` as the repo editing standard with optional `MASTER_PROMPT.md` at repo root honored when present.
10. **Given** `SKILL.md`, **when** content smoke tests run, **then** Step 1 references `<raw-dir>/concept.txt` with fallback `Raw/concept.txt`, Step 6 documents RF-05 preview exit `1` + `qa_report.json` / `qa_ig_mask.jpg` silent-fix behavior, and the skill notes omitting `--broll-index` when the reel uses no B-roll.

### Requirement traceability (Deliverables → implementation → tests)

| RF-06 deliverable | Primary file(s) | `tests/test_packaging.py` coverage |
|-------------------|-----------------|-------------------------------------|
| D1 `GEMINI.md` invariants | `GEMINI.md` | `test_gemini_md_exists_and_nonempty`, content smoke (`Raw/`, `validate`, `qa_ig_mask`, `Broll/index.json` allowed, no external B-roll, read-only social, `@aarya.choudhary18`, export approval gate, editing-standard + `MASTER_PROMPT.md`) |
| D2 Creator mode rules | `.agents/rules/creator-mode.md` | `test_creator_mode_rule_exists`, `test_creator_mode_has_description_and_trigger_frontmatter` |
| D3 `/make-reel` skill | `.agents/skills/make-reel/SKILL.md` | `test_make_reel_skill_frontmatter`, `test_skill_subcommands_registered_in_cli` (`get_command`), full-flag command strings present, concept path, no-B-roll omission, RF-05 preview exit `1`, handle + invariants |
| D4 Style guide | `Style/style-guide.md` | `test_style_guide_exists`, hex tokens `#111114`, `#F5F0E6`, `#B8292F`, `@aarya.choudhary18` ending-card handle |
| D5 `setup_laptop.sh` | `scripts/setup_laptop.sh` | `test_setup_script_exists_executable_bit`, `test_setup_script_bash_n_syntax`, optional grep for `command -v`, `uv sync --extra mac \|\| uv sync`, atomic curl pattern |
| D6 `HOW_TO_USE.md` | `HOW_TO_USE.md` | `test_how_to_use_line_count_max_15`, `test_how_to_use_no_uv_or_ffmpeg_tokens`, subfolder guidance present |
| AC golden validate | `examples/reel2_golden_manifest.json` | `test_golden_manifest_validates_cleanly` (`CliRunner`, repo-root-relative paths) |
| Constraint: creator-friendly errors | `SKILL.md` | `test_skill_instructs_plain_english_errors_and_debug_gating` (positive phrases: plain English / friendly summary; debug only on user request—not a grep ban on the word “traceback”) |

## 4. Proposed Implementation Steps

**Protected paths (do not modify):** `.github/workflows/**`, `.agent-factory.yml`.

**Prerequisite:** Rebase onto the integration branch that satisfies **`depends_on_plan` RF-05**, with `src/reel_factory/cli.py` registering all subcommands the skill invokes. Do not register stub commands solely to satisfy packaging tests.

### Step 1 — `GEMINI.md` (new file, repo root)

Add always-on invariants for Antigravity workspace:

- **Media read-only:** Never delete, rename, or overwrite user content under `Raw/**` or B-roll **video files** under `Broll/` (`*.mp4`, `*.mov`, `*.MOV`, `*.m4v`). Treat those paths as read-only for the agent.
- **`Broll/index.json` exception:** This single metadata file may be updated when tagging new B-roll (append or patch clip entries only; preserve `schema_version`; write atomically via temp file + rename when possible). All other new derived artifacts go under `work/` and `Export/` only.
- **B-roll source of truth:** Use B-roll **only** from existing clips already in `Broll/`. Never search the web, stock sites, or social platforms for footage, and never download or import external B-roll into the repo.
- **Social accounts read-only:** Treat Instagram (**`@aarya.choudhary18`**) and YouTube as reference-only. Never post, like, follow, comment, or modify any account.
- **Repo editing standard:** Follow `GEMINI.md`, `Style/style-guide.md`, and `.agents/skills/make-reel/SKILL.md` as the repo-tracked editing standard. If `MASTER_PROMPT.md` exists at the repo root, honor it for voice and creative direction in addition to those files.
- **Ending-card handle:** Default on-screen ending-card / outro CTA handle is **`@aarya.choudhary18`** unless the creator explicitly requests another handle in-session.
- Before any `uv run reel render`, always run `uv run reel validate` with explicit paths (see Step 3 command block); omit `--broll-index` when the reel uses no B-roll.
- After preview render, inspect `work/<slug>/qa_ig_mask.jpg` (multimodal) and read `work/<slug>/qa_report.json` when RF-05 reports issues; do not present the preview to the creator until QA passes or one silent fix-and-re-render attempt is complete.
- **Final export gate:** Run `render --mode final` only after the creator explicitly says **"approved"** or **"Export final"** following a passing preview QA (same session), or after they confirm they already approved the preview you opened.
- Default communication: warm, plain English; hide CLI tables, JSON manifests, Python stack traces, and FFmpeg unless the user says **"debug"** or **"show technical details"**.
- Prefer `/make-reel` skill when the user wants a reel end-to-end.

**Preserved invariants:** Documentation only—no Python package or CLI behavior changes.

### Step 2 — `.agents/rules/creator-mode.md` (new)

YAML frontmatter (minimum):

```yaml
---
description: Friendly creator-facing tone, macOS preview/Finder helpers, and short confirmations for reel workflow.
trigger: always_on
globs: "**/*"
alwaysApply: true
---
```

Body rules (bullet list):

- Max 1–2 short sentences per confirmation question.
- On macOS, after preview: run `open "work/<slug>/<slug>_preview.mp4"` (shell) when presenting the preview.
- On export approval: `open Export` to reveal upload kit in Finder.
- Never lead with technical vocabulary; translate outcomes (“I tightened the text so it clears the Instagram buttons”).
- On CLI failures: one friendly sentence + offer retry—never paste stack traces unless the user opted into debug.
- Refer to `GEMINI.md` invariants for guardrails (including `Broll/index.json` as the only writable file under `Broll/`, local-only B-roll, read-only social accounts, and export approval before final render).

**Negative cases:** On non-macOS, skip `open` / Finder steps and tell the user where files live in plain language.

### Step 3 — `.agents/skills/make-reel/SKILL.md` (new)

Frontmatter:

```yaml
---
name: make-reel
description: Turn Raw footage and a concept into a validated Instagram reel preview and export kit using local uv reel commands—no API keys, creator-friendly language only.
---
```

**Editing standard (honor in every step):** Apply `GEMINI.md`, `Style/style-guide.md`, and this skill. If `MASTER_PROMPT.md` exists at the repo root, follow it for voice and creative direction alongside those files. Ending-card / outro on-screen handle defaults to **`@aarya.choudhary18`** per the style guide unless the creator overrides in-session.

**Canonical CLI blocks** (use these exact lines in the skill body when the reel uses B-roll; replace `<slug>` and `<raw-dir>` placeholders only; see note below for no-B-roll):

```bash
# Step 2 — analyze (RF-03 picks longest video in <raw-dir>)
uv run reel analyze --raw <raw-dir> --reel-id <slug>
uv run reel broll-prep

# Step 5 — validate (required before every render)
uv run reel validate \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json \
  --broll-index Broll/index.json

# Step 6 — preview render + QA mask
uv run reel render --mode preview \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json \
  --broll-index Broll/index.json

# Step 8 — final export (only after explicit "approved" or "Export final")
uv run reel render --mode final \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json \
  --broll-index Broll/index.json
```

**No-B-roll reels:** When the manifest has no B-roll segments, omit `--broll-index Broll/index.json` from `validate` and `render` commands (keep `--manifest` and `--analysis`).

Instruction body — eight numbered steps (behavior must match; prose may be creator-friendly):

| Step | Action | CLI / artifacts |
|------|--------|-----------------|
| 1 | **Pick raw directory:** Prefer `Raw/<reel-folder>/` (new subfolder per reel). Set `<raw-dir>` to the folder for *this* reel (e.g. `Raw/my-bedtime-reel` → `<raw-dir>` is that folder path). If multiple videos sit **directly** in `Raw/` (not in subfolders), confirm with the creator which clip to use—`analyze` will otherwise pick the **longest** file and may re-edit the wrong reel. Read `<raw-dir>/concept.txt`, falling back to `Raw/concept.txt` if absent; if concept missing, ask exactly one question: *"What is this reel about, and what vibe do you want?"* Derive `<slug>` per clarifying default if unnamed. | — |
| 2 | Analysis + b-roll sheet prep | Commands above with `<raw-dir>` and `<slug>` |
| 3 | For each new `work/_broll_sheets/*.jpg`, multimodal tag → **update `Broll/index.json` only** (English, Hinglish, Devanagari keywords + best action window); select B-roll **only** from existing `Broll/` clips—never search or download external footage; never modify B-roll video files | Schema per `BrollIndex` in RF-01 `schema.py` |
| 4 | Author manifest | Read `Style/style-guide.md` (including **`@aarya.choudhary18`** on ending card), `examples/reel2_golden_manifest.json`, `work/<slug>/analysis.json`, `Broll/index.json` when used → write `work/<slug>/reel_manifest.json` |
| 5 | Validate; on errors fix manifest silently, max 2 retries | Full `validate` command block above, or same without `--broll-index` when no B-roll |
| 6 | Preview render + QA | Full `render --mode preview` block (omit `--broll-index` when no B-roll). **If exit code is `1` because RF-05 QA detected a collision**, this is expected QA—not a crash: read `work/<slug>/qa_report.json`, inspect `work/<slug>/qa_ig_mask.jpg`, silently adjust manifest layout, re-validate, and re-render preview. Repeat silent fix up to once more if needed. For exit `0`, still inspect `qa_ig_mask.jpg` before showing the creator. | `qa_report.json`, `qa_ig_mask.jpg` |
| 7 | Present preview | `open` preview on macOS; plain summary + ask: *"Your preview is open! Tell me if you want any text or clip changed, or say **approved** or **Export final** when you're ready for the upload kit."* |
| 8 | Final export | **Only** when the creator says **"approved"** or **"Export final"**: run `render --mode final` (with or without `--broll-index` per above), write `Export/<slug>_instagram_post.txt` (hook, hashtags, single-keyword comment-to-DM CTA, pinned comment; align with **`@aarya.choudhary18`**), `open Export`, 3-bullet “Ready to Upload” summary. Never auto-export without explicit approval. | Final mp4 under `Export/` or per RF-04 contract |

Explicit skill constraints:

- Do not print raw `reel_manifest.json`, validator JSON, or CLI tables unless the user requests **debug** / **show technical details**.
- On unexpected non-zero CLI exit (not RF-05 preview QA `1`): summarize in plain English and offer retry—do not show Python stack traces or raw stderr by default.
- Never post to or interact with Instagram, YouTube, or other social platforms—local files only; creator uploads manually.
- Slug directory: `work/<slug>/` outputs include `analysis.json`, `reel_manifest.json`, `qa_ig_mask.jpg`, `qa_report.json` (when RF-05 runs), `<slug>_preview.mp4` / final mp4 per RF-04/05 contracts.

**Preserved invariants:** `reel validate` exit codes unchanged (0 = no errors, 1 = errors). `Raw/**` and B-roll **videos** never modified in place.

**Negative / out-of-order cases:**

- Missing `Raw/` video in chosen `<raw-dir>`: stop and ask user to add a clip (prefer a new subfolder under `Raw/`).
- Multiple loose videos in `Raw/` root: confirm selection before `analyze`.
- `validate` still failing after 2 silent retries: apologize in plain English and ask what to change (do not dump issue table).
- User says **"Export final"** without preview QA pass: still require one preview render + mask/`qa_report` check in the same session unless they explicitly say they already approved the open preview.
- User asks for final export without saying **"approved"** or **"Export final"**: remind them to confirm explicitly after reviewing the preview.
- Upstream `analyze` non-zero exit or unexpected `render` failure: friendly sentence + retry offer (see error policy above). RF-05 preview QA exit `1` → silent fix path in Step 6, not generic failure messaging.

### Step 4 — `Style/style-guide.md` (new under `Style/`)

Structured markdown sections: Colors, Typography/Cards, Pacing/Rewinds, Audio, CTA/Outro, B-roll usage.

Lock values from RF-06:

- Flash cards: background `#111114`, max 6 words.
- Info cards: `#F5F0E6`.
- Hook pill: `#B8292F`.
- Max 2–3 rewinds, never mid-word (align with `ERR_REWIND_BUDGET` / word overlap from RF-01).
- Audio: voice-first target `-14 LUFS`, no background music.
- CTA: moving footage underneath; match `framing_mode` / safe zones from golden example.
- **Ending card / outro handle (mandatory default):** Display **`@aarya.choudhary18`** on the ending-card CTA unless the creator explicitly requests a different handle for that reel.

Ensure `Style/` directory exists (`.gitkeep` from RF-01 if needed).

### Step 5 — `scripts/setup_laptop.sh` (new, `chmod +x`)

Idempotent bash script with `set -euo pipefail` where compatible:

1. If not Darwin, print one-line message and exit 1.
2. If `brew` missing, print one-line install URL hint and exit 1.
3. **Dependencies:** If `command -v ffmpeg` fails, then `brew list ffmpeg` or `brew install ffmpeg`. If `command -v uv` fails, then `brew install uv` (or current Homebrew formula name).
4. `cd` to repo root (resolve script dir → parent).
5. **Sync:** If `uname -m` is `arm64`, run `uv sync --extra mac || uv sync` so an optional MLX extra failure does not abort setup; else `uv sync`.
6. **Face model:** If `.cache/models/face_landmarker.task` missing, prefer `uv run python -c '…'` calling RF-03 `ensure_face_landmarker_model()`; if helper absent, `curl -fsSL --retry 2 --max-time 120 -o .cache/models/face_landmarker.task.tmp <URL-from-RF-03>` then `mv` into place (create `.cache/models/` first).
7. **SFX:** If `assets/sfx/whoosh.wav` or `pop.wav` missing, generate short low-volume placeholders with `ffmpeg` lavfi (`sine` / `anoisesrc`) only—do not copy RF-02 test fixtures.
8. `uv run reel doctor`; on success print green “Ready! Open this folder in Antigravity IDE and type /make-reel”.

**Risks:** `curl` model download timeout — `--retry 2` and `--max-time 120`; `brew` network failures — print actionable message.

### Step 6 — `HOW_TO_USE.md` (new, ≤15 lines)

Three steps only, non-technical:

1. Run the setup script once (double-click or Terminal—wording avoids `uv` / `ffmpeg` / `JSON`).
2. For each new reel, put your clip (and optional short concept note) in **its own folder** under `Raw/`, e.g. `Raw/my-bedtime-reel/`—so the app always works on the right video.
3. Open this folder in Antigravity and type `/make-reel`.

No jargon (`uv`, `ffmpeg`, `JSON` forbidden).

### Step 7 — `tests/test_packaging.py` (new)

Implement tests mapped in §3 traceability table:

- Use `pathlib.Path` repo root: `REPO_ROOT = Path(__file__).resolve().parents[1]`.
- `test_skill_subcommands_registered_in_cli`: regex `uv run reel ([a-z][a-z0-9-]*)` on skill body; `from reel_factory.cli import app`; `import typer.main`; compare token set to `set(typer.main.get_command(app).commands.keys())`.
- `test_setup_script_bash_n_syntax`: `subprocess.run(["bash", "-n", path], check=True)`.
- `test_golden_manifest_validates_cleanly`:

```python
from pathlib import Path
from typer.testing import CliRunner
from reel_factory.cli import app

REPO_ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()
result = runner.invoke(
    app,
    [
        "validate",
        "--manifest", str(REPO_ROOT / "examples/reel2_golden_manifest.json"),
        "--analysis", str(REPO_ROOT / "examples/reel2_sample_analysis.json"),
        "--broll-index", str(REPO_ROOT / "examples/reel2_broll_index.json"),
    ],
)
assert result.exit_code == 0
```

- `test_skill_instructs_plain_english_errors_and_debug_gating`: assert skill body contains explicit guidance to summarize failures in plain English and to show technical/debug output only when the user asks (e.g. “debug”, “show technical details”)—**do not** fail on the substring `traceback` appearing in “never show tracebacks” prose.
- Assert `HOW_TO_USE.md` line count ≤ 15 and mentions per-reel subfolders under `Raw/`.
- Assert `GEMINI.md` distinguishes B-roll videos (read-only) from `Broll/index.json` (writable metadata), forbids external B-roll search/download, documents read-only social accounts, export approval gate, and `@aarya.choudhary18`.
- Assert `Style/style-guide.md` and `SKILL.md` include `@aarya.choudhary18`; assert `SKILL.md` covers concept path `<raw-dir>/concept.txt`, RF-05 preview exit `1` / `qa_report.json`, no-B-roll `--broll-index` omission, and **"approved"** / **"Export final"** gating.

Keep tests offline (no network); golden validate is in-process only.

### Step 8 — `Export/<slug>_instagram_post.txt` format (documented in skill, not committed)

Template in `SKILL.md` for the agent to write at export time:

1. Hook caption (1–2 lines).
2. Hashtag block.
3. Single-keyword “Comment \<KEYWORD\> to get …” CTA.
4. Pinned comment line.

Reference account **`@aarya.choudhary18`** in caption/hashtags as appropriate; the creator uploads manually—no automated posting.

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

Manual macOS smoke (post-merge): `./scripts/setup_laptop.sh`, open repo in Antigravity, invoke `/make-reel` with sample clip in `Raw/<folder>/`—confirm preview `open`, RF-05 mask review, explicit approval before final export, and Finder on `Export/`.

### Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| **AuthZ / data** — Agent mutates wrong files under `Broll/` | `GEMINI.md` + skill: videos read-only; only `Broll/index.json` writable |
| **External B-roll** — Agent searches or downloads footage | `GEMINI.md` + Step 3: local `Broll/` only; no web/stock/social imports |
| **Social automation** — Agent posts or engages on IG/YT | `GEMINI.md` + skill: Instagram `@aarya.choudhary18` and YouTube read-only |
| **Premature final export** — Final render without creator sign-off | Explicit **"approved"** / **"Export final"** gate in `GEMINI.md` and Step 8 |
| **Wrong raw clip** — Longest-in-dir vs. creator intent | Subfolder-per-reel in `HOW_TO_USE` + Step 1 confirmation when multiple root-level videos |
| **RF-05 preview exit `1` treated as crash** | Step 6: read `qa_report.json` + mask; silent fix and re-render |
| **Integration order** — Packaging tests before RF-05 | `depends_on_plan` RF-05; stack PR on engine branch |
| **CLI drift** — Skill cites unknown subcommand | `test_skill_subcommands_registered_in_cli` via `get_command(app).commands` |
| **Typer introspection bug** — `registered_commands` names are `None` | Mandate `typer.main.get_command(app).commands.keys()` in tests and this plan |
| **Golden validate cwd** — Relative example paths break under pytest | `REPO_ROOT`-absolute paths in `test_golden_manifest_validates_cleanly` |
| **External timeout** — Model download in setup | `curl --retry 2 --max-time 120`, atomic `.tmp` + `mv` |
| **MLX optional extra** — `uv sync --extra mac` fails on some Macs | `uv sync --extra mac \|\| uv sync` on `arm64` |
| **Schema / migration** — `Broll/index.json` shape | Step 3: append/update clip entries only; do not change `schema_version` |
| **Auth** — None for local reel CLI | N/A |
| **macOS-only `open`** | Rule documents non-mac fallback text |
| **Creative drift vs. `MASTER_PROMPT.md`** | Editing-standard precedence: repo files + honor root `MASTER_PROMPT.md` when present |

**Preserved invariants (engine):** `reel validate` severity exit codes; golden manifest remains valid; no changes to validator codes.

**Negative cases:** Stale `work/<slug>` from prior run — skill should reuse slug folder when user continues same reel; new slug when new concept/clip set in a new `Raw/<folder>/`.

### Rollback

- Documentation-only files: revert PR commit; no runtime impact.
- If `setup_laptop.sh` breaks local env: users re-run after fix; `uv sync` is idempotent; no DB migrations.
- Zero-downtime: local-first; no deploy step (`deploy_mode: local`).