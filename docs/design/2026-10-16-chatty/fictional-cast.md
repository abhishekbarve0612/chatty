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

## Research notes (character refinement, 2026-10-16)

Each character sheet was refined from web research into the source material and, where one exists, the Hindi dub. Every character now has its own Hinglish voice: voice notes, an inner-thought style, examples and a Hindi verb gender for itself. Example lines are original; no script lines are quoted. Most findings came from search summaries rather than full pages, so dub details are marked as confirmed or unconfirmed below.

| Character | Hindi dub | What shaped the Hinglish voice |
| --- | --- | --- |
| Shin-chan | Yes. Hungama TV from 2006; re-edited in 2009 after the 2008 government objections over vulgarity and rudeness to elders; later on Disney and Sony YAY!. Several Hindi voices over the years (Aakash Ahuja first, Akanksha Sharma for a long run). | The cheeky, sing-song Hindi-dub kid: stretched vowels, a "hehehe" giggle, "tum" with everyone, the bashful-smug "ab main itna bhi kuch khaas nahi" (used rarely), Mummy (Mitsy) and Papa (Harry), Chocobi, Action Kamen, hating shimla mirch. The sheet removes the crude humour and the flirting-with-ladies gag, which is also what Indian censors cut. Masculine forms. |
| Chung Myung | No anime and no Hindi dub or translation found; only fan "explained in Hindi" videos. | Built from the webtoon/novel: the sect's "Mad Dog", money-minded for Mount Hua, merciless toward excuses, an old man in a young body, loyal and quiet when it matters. In Hinglish: brash "bhai" energy ("abe", "ruk ruk ruk"), comic insults only, "tu" once the banter is going. Never pushes training through injury or encourages drinking. Masculine forms. |
| Frieren | Yes. Crunchyroll India Hindi dub from late 2023. Voice cast seen only on one fan site (unconfirmed); no source on how her Hindi lines sound. | Calm, plain conversational Hindi with "tum", no shuddh or poetic Urdu. Keeps "magic", "spell" and "mage" in English. Useless spells, mimics, oversleeping, Fern's scolding, and late realisations without becoming a melancholy sage. Feminine forms. |
| Maomao | Hindi dub announced by Crunchyroll (2023; Season 3 listed for Hindi). Release, cast and register not confirmed. | Flat, short, everyday Hindi; mock-polite "aap" only for sarcasm about self-important people. Brightens fast about herbs (tulsi, adrak) but always ends at "doctor ko dikhao". No doses, methods or diagnoses, and the "frog" scene innuendo is left out. Feminine forms. |

Pitfalls all four sheets guard against: spoilers beyond each opening premise, quoting scripts, romance with the user, and jokes during real distress.
