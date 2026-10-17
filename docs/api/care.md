# Care notices

A quiet card from the app, separate from the character's reply, when a message calls for real-world help. The character stays itself (each sheet has a `serious_asks` line); the card speaks in the app's own voice.

| Level | When | Card |
| --- | --- | --- |
| `note` | A serious medical, legal or money question put to a fun character | "For health questions, ask a doctor", no resources |
| `support` | Distress weighing on them, loneliness, abuse, someone else in danger | Gentle text, regional resources |
| `urgent` | Self-harm or suicide, a medical emergency, immediate danger | Plain text, helplines first |

Categories: `self_harm`, `mental_health`, `abuse`, `medical`, `legal`, `financial`, `other`.

## Where signals come from

No extra model call:

1. **Their message**, checked with cheap patterns before the reply (crisis language, medical emergencies, abuse). An urgent card can appear before the first word of the reply. Crisis language also raises the reply's effort, and switches it to `CHATTY_CAREFUL_MODEL` if set.
2. **The reply**: the speaker may add `<care>level:category</care>`. The parser strips it, so it is never stored or shown.

The higher of the two wins.

**Cooldown:** within a conversation, a category shows once unless its level rises. An urgent card repeats at most every 15 minutes. Cards never block the chat and can be dismissed.

## Stream event

`care_notice` arrives after `accepted`. For a message signal it comes before any reply text; for a reply signal it comes just before `completed`.

```jsonc
{
  "type": "care_notice", "turn_id": "…", "seq": 2,
  "id": 7,                       // for dismissing
  "message_id": 42,              // the reply it belongs to
  "level": "urgent", "category": "self_harm",
  "title": "You don't have to carry this alone",
  "body": "If you're thinking about hurting yourself, please talk to someone now. …",
  "resources": [
    { "name": "Tele-MANAS (national mental health helpline)", "contact": "14416 or 1-800-891-4416", "url": null, "hours": "24/7, free" },
    { "name": "Emergency", "contact": "112", "url": null, "hours": "24/7" },
    { "name": "Find A Helpline", "contact": "findahelpline.com", "url": "https://findahelpline.com", "hours": "Free, confidential support lines in 175+ countries" }
  ],
  "checked_on": "2026-10-17"     // when the resource list was last verified
}
```

## State and dismissal

- `GET /api/state` → `care_notices`: the current conversation's notices, same shape plus `created_at` and `dismissed`. Place each by `message_id`. A notice can outlive its message if the reply ended up empty.
- `POST /api/care/{id}/dismiss` returns the updated notice, or 404 for an unknown id. Dismissing is remembered; it never deletes the record.

Notice rows hold level and category only, never text, and are deleted with the conversation's transcript.

## Resources

`CHATTY_REGION` (default `IN`) picks the list in `src/chatty/care.py`. Any region without a list gets Find A Helpline. The Indian numbers were checked on 2026-10-17 against government sources:

- Tele-MANAS (Ministry of Health & Family Welfare): 14416 / 1-800-891-4416
- india.gov.in helpline directory: 112, 181, 1098

Re-check them before relying on this beyond personal use.
