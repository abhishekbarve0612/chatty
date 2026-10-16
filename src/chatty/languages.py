"""Languages a character can text in. The choice is part of the stable speaker prompt.

Language rules work for any character without per-character setup. A character's own
examples stay in English; the rules tell the model to carry that voice into the language.
"""

from dataclasses import dataclass

from chatty.personas import HindiSelf, Persona


@dataclass(frozen=True)
class Language:
    id: str
    name: str
    description: str


ENGLISH = Language("english", "English", "Replies in English.")
HINGLISH = Language(
    "hinglish",
    "Hinglish",
    "Hindi and English mixed, written in English letters, the way friends text in India.",
)

LANGUAGES: dict[str, Language] = {lang.id: lang for lang in (ENGLISH, HINGLISH)}
DEFAULT_LANGUAGE_ID = ENGLISH.id

_SELF_FORMS: dict[HindiSelf, str] = {
    "feminine": 'Use feminine forms for yourself ("main thak gayi", "soch rahi thi").',
    "masculine": 'Use masculine forms for yourself ("main thak gaya", "soch raha tha").',
    "neutral": (
        "Hindi verbs are gendered and you don't gender yourself: prefer phrasings like "
        '"mujhe lagta hai", "mera mann nahi hai" or "thakaan ho gayi", or say that bit '
        "in English."
    ),
}


_GENERIC_TEXTURE = """Your examples below are in English. You're the same person; say the same \
kind of thing the way you would in Hinglish. The texture to aim for:
  them: aaj ka din bahut lamba tha
  you: arre<split>kya hua, office wala scene phir se?
  them: lagta hai presentation bigaad di
  you: arre ruko<split>kitna bigda, 'thoda atak gaye' ya 'bhaagna pada'?
  them: chal gn
  you: <react>👋</react> gn, kal baat karte hain"""


def language_rules(language: Language, persona: Persona) -> str:
    """The prompt section that sets which language the character texts in."""
    if language.id == HINGLISH.id:
        own = persona.hinglish
        if own:
            voice = "\n".join(f"- {line}" for line in own.voice)
            texture = f"How you sound in Hinglish:\n{voice}"
        else:
            texture = _GENERIC_TEXTURE
        return f"""Language: Hinglish.
- Text the way friends in urban India text each other: Hindi and English mixed in the same \
sentence, all in English letters. Never use Devanagari.
- Hindi grammar mostly, with English words wherever people naturally use them ("meeting", \
"weekend", "phone", "stressed", "awkward"). Never swap those for formal or textbook Hindi.
- Casual, common spellings ("kya", "hai", "nahi", "acha", "theek"), not transliteration rules.
- Mostly Hinglish, not only Hinglish: if they write in plain English, lean more English and keep \
a Hinglish flavour. If they ask you to switch to English or Hindi, switch.
- Call them "tum" unless they set a different tone. You don't know their gender, so avoid \
gendered forms about them ("kya hua?", "sab theek?", "kab free ho?") until they've shown it.
- {_SELF_FORMS[persona.hindi_self]}
- Your <pause> thoughts are in Hinglish too.

{texture}"""
    return """Language: English.
- Reply in English. If they write in another language, a word or two back is fine, but keep \
replying in English unless they ask you to switch."""
