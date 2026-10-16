# Chatty visual directions

Generated with 12UI on 2026-10-16 from a synthetic Phase 0 conversation brief. These are design images, not screenshots of an implemented app. No real messages, transcripts, or credentials were supplied.

Source run: `crt-a153e8b3536459070d12db2a21efe81be369aacd`.
Resumable local run: `/var/folders/2r/045m6l_x5k35k1x7v4c2rgwh0000gn/T/12ui-chatty-is-a-minimal-7OAZTi`.
Selection: original **A**, refined into **Refined A — passed notes**, approved by the user on 2026-10-16 (“Yes, looks great.”). Ease of use takes priority over strict minimalism. The shared-notebook direction is settled; the adaptation is not yet implemented.

| Candidate | Character | Assessment |
| --- | --- | --- |
| [A](A.png) | Pale green, photographic characters, persistent sidebar | Strong app shell for later expansion. Remove decorative photograph/quote, unsupported archive previews, presence/read receipts, attachment icon, and duplicate New conversation controls. |
| [B](B.png) | Focused single-column conversation, quiet yellow accent, illustrated identity | Initial designer recommendation for a very minimal Phase 0; user preferred A. Comfortable measure, but too close to familiar messaging to supply the requested personality by itself. |
| [C](C.png) | Translucent glass, blue accents, large playful avatars | Too much surface treatment for the current brief; lower readability and more visual distraction. Not recommended as the baseline. |
| [D](D.png) | Spacious violet, playful characters, header persona choices | Plausible more playful alternative. Reduce header/message scale, remove unsupported attachment/presence cues, and anchor the aside to its assistant reply. |

All candidates are exploratory and contain model-added affordances despite the prompt constraints. Image fidelity never overrides backend capability or the UX contract. No “online” dot, upload control, archive, read receipt, or fabricated memory feature should survive into the implementation without an actual contract.

## Selected A adaptation: shared notebook

- Keep A's soft green palette, calm character rail, portrait identity, and generous whitespace.
- Reimagine short utterance groups as notes passed across a shared page, with restrained asymmetric corners and small ink-like accents. Maintain clear ownership and reading order.
- Replace fabricated conversation previews with actual persona names/descriptions. No unsupported archive history or presence.
- Put Preferences behind one labelled control; collapse the rail into a character sheet on small screens.
- Show Stop only for a live reply; Send remains a separate available action for new input.
- Attach “A little aside” to the margin of its assistant note, collapsed by default. Open it as a readable disclosure, not a mandatory animation or hidden hover target. The fictional cue is optional, not a claim about hidden reasoning.
- Emoji tapbacks behave like small stickers attached to the user's note. They preserve the real reaction event rather than generating extra messages.
- Use real stored timestamps if shown, not the synthetic times from the image.
- Place later “Their mind” navigation beside the conversation as a contextual drawer. Keep it absent from the working Phase 0 UI until memory APIs exist.

After selection, use the chosen original image as the 12UI Branch source for companion screens/states. Preserve the original PNG as the comparison target. Adopt approved tokens in runtime CSS and DESIGN.md together; do not mix unrelated candidate themes.

Expansion run: `/tmp/chatty-notebook-design-20261016`; four requested states: conversation, expanded aside, preferences/character drawer, and clearly labelled future memory drawer. The future memory screen must remain an explicit design preview until real APIs exist.

## Sibling-state exploration

- [Conversation state](notebook/conversation.png)
- [Expanded aside](notebook/aside-expanded.png)
- [Preferences](notebook/preferences.png)
- [Future memory preview](notebook/memory-preview.png)

Review: this Branch expansion preserves A's visual consistency but retains too much ordinary messenger geometry. It also reintroduces attachment/presence/read-receipt affordances and decorative photography; these are not approved. Its preferences copy invents different persona descriptions and describes asides as extra advice, which is wrong for the actual fictional cue. Keep these as exploration records, not as implementation specifications. The future memory screen is explicitly labelled and provides a useful keepsake direction, but its handwritten body text must become normal readable type.

A final two-candidate redesign explores a genuinely changed main-screen composition while retaining A's style. Run: `/var/folders/2r/045m6l_x5k35k1x7v4c2rgwh0000gn/T/12ui-redesign-chatty-s-main-zt8kHw`, hosted run `crt-eff871306a39531d86f9a0d4e2085dc08c4ca5ee`. Both images were inspected.

- [Refined A — passed notes](notebook/refined-A.png): approved visual direction. Paper-slip entries, a quiet margin line, small sticker tapbacks, and a folded aside establish more visual identity. Preserve this composition while reducing literal texture only if readability or performance requires it.
- [Refined B — margin annotation](notebook/refined-B.png): useful alternative aside placement, but wrongly reuses Jules's portrait as the user and adds decorative quote copy. Do not adopt those details.

Neither refined image is a final implementation target without corrections. Refined A still duplicates Preferences, includes an unsupported attachment icon, omits a clear brand header, and invents persona labels. Use the actual backend labels: Mira warm/easygoing; Jules dry wit; Sam thoughtful/candid. Restore a truthful Demo replies label, use one Preferences entry, remove attachments, and group assistant entries rather than repeating a portrait for every bubble. The aside's paperclip is a disclosure cue, not an upload action. No further image generation is required to understand those corrections.

Related: [frontend UX design](../../superpowers/specs/2026-10-16-chatty-frontend-ux.md), [behavior contract](../../../UX-CONTRACT.md), [current visual baseline](../../../DESIGN.md).
