# Reply language API

The character can reply in one of two languages:

| `id` | Name | What it means |
| --- | --- | --- |
| `english` | English | Replies in English (the default). |
| `hinglish` | Hinglish | Hindi and English mixed, written in English letters, the way friends text in India. Never Devanagari. |

The language is a guide, not a lock. In Hinglish, the character leans more English if you write in plain English, and switches language if you ask it to. In English, it may echo a word back if you write in another language, but keeps replying in English.

## Reading and changing it

`GET /api/state` (and every `PATCH /api/settings` response) includes:

```jsonc
{
  "language": "hinglish",
  "languages": [
    { "id": "english",  "name": "English",  "description": "Replies in English." },
    { "id": "hinglish", "name": "Hinglish", "description": "Hindi and English mixed, written in English letters, the way friends text in India." }
  ]
}
```

To change it, call `PATCH /api/settings` with `{ "language": "hinglish" }`. An unknown id returns 422 with code `bad_setting`.

- The setting is app-wide and applies to every character.
- It takes effect from the next reply. The current conversation carries on, unlike switching character, which starts a new conversation.
- Build the picker from `languages`, not a hard-coded list, so new languages appear without UI changes.

## Notes

- **Cost.** The language is part of the cached part of the prompt, so the first reply after a switch re-caches it. That costs about as much as the first reply of a conversation. Later replies are back to normal.
- **Safety and tone signals** recognise common Hinglish whatever the setting. Distress phrases like "jeene ka mann nahi" take the same careful path as English ones, and sign-offs like "chalo theek hai gn" are treated as closers.
- **Gender.** Hindi verbs are gendered. In Hinglish the character avoids gendered forms about you until you've shown which you use. A character uses neutral phrasings for itself unless its `hindi_self` (in `src/chatty/personas.py`) is `feminine` or `masculine`.
- **Demo mode** (no API key) answers in a little canned Hinglish too, so the setting can be tried offline.
- **Characters.** A character needs nothing per language: its English examples set its personality, and the language rules carry that voice into Hinglish. A character can also carry its own `hinglish` voice (voice notes, thought style and examples), which replaces the generic Hinglish texture and its English examples in Hinglish mode.
