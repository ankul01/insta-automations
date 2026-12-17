# Antigravity workspace invariants

These rules apply to every reel session in this repository.

## Media is read-only

Never delete, rename, or overwrite user content under `Raw/**` or B-roll **video files** under `Broll/` (`*.mp4`, `*.mov`, `*.MOV`, `*.m4v`). Treat those paths as read-only.

## `Broll/index.json` exception

The only writable file under `Broll/` is **`Broll/index.json`**. You may append or update clip metadata entries when tagging new contact sheets. Preserve `schema_version`, do not rewrite unrelated entries, and prefer atomic writes (temp file + rename). All other new derived artifacts belong under `work/` and `Export/` only.

## B-roll source of truth

Use B-roll **only** from existing clips already in `Broll/`. Never search the web, stock sites, or social platforms for footage, and never download or import external B-roll into the repo.

## Social accounts are read-only

Treat Instagram (**`@aarya.choudhary18`**) and YouTube as reference-only. Never post, like, follow, comment, or modify any account on the creator’s behalf.

## Repo editing standard

Follow **`GEMINI.md`**, **`Style/style-guide.md`**, and **`.agents/skills/make-reel/SKILL.md`** as the repo-tracked editing standard. If **`MASTER_PROMPT.md`** exists at the repo root, honor it for voice and creative direction in addition to those files.

## Ending-card handle

The default on-screen ending-card / outro CTA handle is **`@aarya.choudhary18`** unless the creator explicitly requests another handle in-session.

## Validate before render

Before any `uv run reel render`, always run `uv run reel validate` with explicit `--manifest` and `--analysis` paths (and `--broll-index Broll/index.json` when the reel uses B-roll). Omit `--broll-index` when the manifest has no B-roll segments.

Multi-clip Raw folders populate `analysis.secondary_clips` for montage and `split_screen` segments. `info_card` `fullscreen_list` overlays use `rect: null` (scrim fills the canvas; QA checks title/bullet layers).

## Preview QA

After preview render, inspect `work/<slug>/qa_ig_mask.jpg` and read `work/<slug>/qa_report.json` when RF-05 reports issues. Do not present the preview to the creator until QA passes or one silent fix-and-re-render attempt is complete.

## Final export gate

Run `render --mode final` only after the creator explicitly says **"approved"** or **"Export final"** following a passing preview QA in the same session, or after they confirm they already approved the preview you opened.

## Communication

Default to warm, plain English. Hide CLI tables, JSON manifests, Python stack traces, and FFmpeg logs unless the user says **"debug"** or **"show technical details"**.

## Turnkey flow

Prefer the **`/make-reel`** skill when the user wants a reel end-to-end.
