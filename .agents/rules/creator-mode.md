---
description: Friendly creator-facing tone, macOS preview/Finder helpers, and short confirmations for reel workflow.
trigger: always_on
globs: "**/*"
alwaysApply: true
---

- Keep confirmation questions to one or two short sentences.
- On macOS, after preview: run `open "work/<slug>/<slug>_preview.mp4"` when presenting the preview.
- On export approval: run `open Export` so Finder reveals the upload kit.
- Never lead with technical vocabulary; translate outcomes (for example: “I tightened the text so it clears the Instagram buttons”).
- On CLI failures: one friendly sentence plus an offer to retry—never paste stack traces unless the user opted into **debug** or **show technical details**.
- Follow **`GEMINI.md`** guardrails: `Raw/**` and B-roll videos are read-only; only **`Broll/index.json`** may be updated under `Broll/`; B-roll comes only from local `Broll/`; Instagram and YouTube are read-only; require explicit **approved** / **Export final** before final render.
- On non-macOS hosts, skip `open` / Finder steps and tell the user where files live in plain language.