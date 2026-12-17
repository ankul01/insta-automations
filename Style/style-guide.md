# Parenting reel style guide

Default aesthetic for manifests authored in this repo. The ending-card / outro on-screen handle is **`@aarya.choudhary18`** unless the creator explicitly requests a different handle for that reel.

## Colors

- Flash cards: background **`#111114`**, maximum six words on screen.
- Info cards: background **`#F5F0E6`**.
- Hook pill / badge: **`#B8292F`**.

## Typography and cards

- Keep on-screen text short and legible at 1080×1920; flash lines ≤6 words.
- Align card placement with `framing_mode` and safe zones from `examples/reel2_golden_manifest.json`.

## Pacing and rewinds

- Use at most two or three rewinds per reel.
- Never cut mid-word; respect word timings from `analysis.json` (validator `ERR_REWIND_BUDGET` / overlap rules).

## Audio

- Voice-first mix targeting **-14 LUFS**.
- No background music under narration.

## CTA and outro

- CTA sits over moving footage; match golden-example timing and fade behavior.
- **Ending card (mandatory default):** display **`@aarya.choudhary18`** on the ending-card CTA unless the creator overrides in-session.

## B-roll usage

- Select clips only from local `Broll/` using `Broll/index.json` metadata.
- Prefer action windows tagged in the index; never import external footage.