# Four-character cast

Approved cast: Shin-chan, Chung Myung, Frieren and Maomao. These are fan interpretations with original dialogue for the existing notebook interface. No new screen or layout was introduced. Shared Avatar, CharacterChoices, Dialog, and SpendingSheet remain the canonical owners.

## Voice and rhythm

| Character | Conversational instinct | Reason to hesitate |
| --- | --- | --- |
| Shin-chan | Impulsive, playful, concrete associations | Trouble, reward, genuine hurt |
| Chung Myung | Blunt, competitive, loyal | Strategy, responsibility, consequences |
| Frieren | Quiet, curious, understated | Small details acquire emotional meaning |
| Maomao | Observant, practical, skeptical | Inconsistent evidence or risk in speaking up |

The stable speaker prompt includes the character's pause motives and recall style. Pause budgets remain soft anti-repetition hints. Fictional asides are not private model reasoning. Recall styles only act on supplied context; durable memory extraction remains future work.

Each persona has a new ID, independent last-seen time and previous-tail context. Retired active sessions end through normal retention rather than appearing under a new identity. Legacy cost labels and app totals are preserved.

Earlier characters with usage can still be inspected and exported in Spending, without reappearing as chat choices. The default demo uses distinct canned replies, prioritizes delicate/serious messages, and only uses the study example for its exact intended prompt. It is not a substitute for hosted-model voice testing.

## Portrait assets

Generated with the built-in image generation tool. Original PNGs remain in the local generated-images directory. Runtime WebP files are 256 × 256, encoded at quality 88 without semantic edits, and live in `web/public/assets/`:

- `shinchan.webp`
- `chung-myung.webp`
- `frieren.webp`
- `maomao.webp`

Shared prompt: One square head-and-shoulders chat avatar for Chatty's warm paper notebook. Recognizable fan art, soft hand-painted gouache, expressive linework, subtle paper texture, restrained colors, ivory background. Large centered face readable at 58 pixels, uncluttered silhouette. No text, watermark, border, or other people.

Character prompts:

- Shin-chan: preschool boy with thick dark eyebrows, short black hair, round cheeky face, red shirt, playful grin; retain cartoon child proportions, ochre accent.
- Chung Myung: young-looking martial artist, long dark hair tied high, face-framing strands, sharp dark eyes, confident grin, white/dark Mount Hua robes and small plum blossom detail; muted plum accent, no beard or armor.
- Frieren: female elf mage, silver-white twin tails, long pointed ears, green eyes, gold/red earrings, white high-neck tunic with gold trim, reserved expression; muted lavender accent.
- Maomao: female apothecary, dark teal low braids and bangs, green eyes, subtle freckles, green robe with red collar, skeptical expression; muted jade accent.

Only the character portraits and fallback tints change visually. The approved notebook reference still governs geometry, typography, control states and responsive behavior; there is no new design conversion or external screenshot upload.
