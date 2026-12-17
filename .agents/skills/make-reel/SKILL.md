---
name: make-reel
description: Turn Raw footage and a concept into a validated Instagram reel preview and export kit using local uv reel commands—no API keys, creator-friendly language only.
---

# Make reel (turnkey)

Apply **`GEMINI.md`**, **`Style/style-guide.md`**, and this skill on every step. If **`MASTER_PROMPT.md`** exists at the repo root, follow it for voice and creative direction alongside those files. Default ending-card / outro handle: **`@aarya.choudhary18`** unless the creator overrides in-session.

B-roll comes **only** from existing clips in **`Broll/`**—never search or download external footage. Instagram (**`@aarya.choudhary18`**) and YouTube are read-only references; never post or interact on the creator’s behalf.

After first-time setup (`scripts/setup_laptop.sh`), `uv run reel doctor` should report a healthy environment before you start a reel.

## Canonical CLI blocks (with B-roll)

Replace `<slug>` and `<raw-dir>` only.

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

### No-B-roll variant

```bash
uv run reel validate \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json

uv run reel render --mode preview \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json

uv run reel render --mode final \
  --manifest work/<slug>/reel_manifest.json \
  --analysis work/<slug>/analysis.json
```

## Eight-step flow

### 1. Pick raw directory and concept

Prefer `Raw/<reel-folder>/` (one subfolder per reel). Set `<raw-dir>` to that folder (e.g. `Raw/my-bedtime-reel`).

For **Talking-Head** reels, one primary angle is enough. For **Action Montage** or `split_screen` beats, place **multiple clips** in the same `Raw/<reel-folder>/`; `analyze` sets `primary_clip` to the longest file and `secondary_clips` to the rest (sorted by filename).

If multiple videos sit **directly** in `Raw/` (not in subfolders), confirm with the creator which clip to use—`analyze` picks the **longest** file and may target the wrong reel.

Read **`<raw-dir>/concept.txt`**, falling back to **`Raw/concept.txt`** if missing. If no concept is available, ask exactly one question: *"What is this reel about, and what vibe do you want?"*

Derive `<slug>` from the main clip basename plus a short date stamp (lowercase, `[a-z0-9-]` only) when the creator does not name one.

### 2. Analysis and b-roll sheets

Run the Step 2 commands above with `<raw-dir>` and `<slug>`.

### 3. Tag new b-roll sheets

For each new `work/_broll_sheets/*.jpg`, tag visually and **update `Broll/index.json` only** (English, Hinglish, Devanagari keywords plus best action window). Select B-roll **only** from existing `Broll/` clips—never search or download external footage; never modify B-roll video files.

### 4. Author manifest

Read `Style/style-guide.md` (including **`@aarya.choudhary18`** on the ending card), `examples/reel2_golden_manifest.json`, `work/<slug>/analysis.json`, and `Broll/index.json` when used. Write `work/<slug>/reel_manifest.json`.

RF-07 layout: use `split_screen` for dual angles; `narrative_captions` when there is little or no speech; `info_card` with `style: "fullscreen_list"` and **`rect: null`** for full-canvas lists (floating cards keep explicit rects). Montage pacing target **18–28s** when narration is sparse.

### 5. Validate

Run the validate command block (with or without `--broll-index` per above). On errors, fix the manifest silently and retry validate up to two times.

### 6. Preview render and QA

Run `render --mode preview` (omit `--broll-index` when no B-roll).

**RF-05 preview exit code `1`:** When preview exits `1` because visual QA detected a layout collision, this is expected QA—not a generic crash. Read `work/<slug>/qa_report.json`, inspect `work/<slug>/qa_ig_mask.jpg`, silently adjust manifest layout, re-validate, and re-render preview (up to one more silent fix if needed).

For exit `0`, still inspect `qa_ig_mask.jpg` before showing the creator.

### 7. Present preview

On macOS: `open "work/<slug>/<slug>_preview.mp4"`. Give a plain summary and ask: *"Your preview is open! Tell me if you want any text or clip changed, or say **approved** or **Export final** when you're ready for the upload kit."*

### 8. Final export

Run `render --mode final` **only** when the creator says **"approved"** or **"Export final"** (after preview QA passed in this session, or after they confirm they already approved the open preview).

Then write `Export/<slug>_instagram_post.txt` with:

1. Hook caption (1–2 lines).
2. Hashtag block.
3. Single-keyword “Comment \<KEYWORD\> to get …” CTA.
4. Pinned comment line.

Reference **`@aarya.choudhary18`** in caption/hashtags when appropriate. Run `open Export` on macOS. End with a three-bullet “Ready to Upload” summary. Never auto-export without explicit approval.

## Error and debug policy

Summarize unexpected CLI failures in **plain English** and offer a retry—do not show Python stack traces or raw stderr by default.

Show technical detail (JSON manifests, validator tables, CLI logs) only when the user asks for **debug** or **show technical details**.

RF-05 preview QA exit `1` follows the silent-fix path in Step 6, not generic failure messaging.