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

## Format decision tree (RF-07)

- **Talking-Head:** one primary angle in `Raw/<reel-folder>/`; `speaker` segments dominate; standard or chin-safe framing.
- **Action Montage:** multiple angles in `Raw/<reel-folder>/` (`analysis.secondary_clips`); combine `montage_broll`, `split_screen`, and `narrative_captions`; target **18–28s** pacing when words are sparse.
- **Framed 4:3 top header:** `framed_4x3_top_header` shows `top_header_text` in the upper band; hook badge sits below the header window.

## Montage primitives

- **`split_screen`:** top (`secondary_source_path`) / bottom (`source_path`) with `split_ratio` 0.3–0.7; use for dual-angle beats.
- **`narrative_captions`:** timed on-screen lines when Whisper has no words; keep lines ≤8 words (validator warns above that).
- **`info_card` `fullscreen_list`:** set **`rect: null`** — dark scrim fills the canvas; title and bullets are separate safe-zone layers for QA.
- **Floating `info_card`:** does not suppress kinetic captions; only `flash_card` and `fullscreen_list` suppress captions during their windows.
- Montage-heavy reels may skip `ERR_SPEAKER_ANCHOR` when `narrative_captions` exist or montage share ≥45% with speaker share &lt;55%; still end with a short `speaker` `is_final_outro` segment.