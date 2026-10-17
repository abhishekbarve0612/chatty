"""Recall: what's on the character's mind for this reply. No model call, ~ms.

Before every reply, the current message (and, more weakly, the last couple of messages)
is matched against remembered notes, people and threads. A few candidates make the
"on your mind" board, each tagged vivid, hazy or faint so the character's wording
matches its confidence. A thread that has come due can be offered as an opener on the
first message of a conversation.

Recall works within a time budget; whatever it found when the budget runs out is used.
It never waits on anything slower, and it never calls a model.
"""

import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from chatty.memory import Closeness, Memory, Note, Thread, vividness_of
from chatty.prompt import BoardItem

BOARD_SIZE = 3
SPREAD = 0.3  # share of a direct hit's score passed to memories about the same people
BUDGET_SECONDS = 0.05

_WORD = re.compile(r"[\w']+", re.UNICODE)

STOPWORDS = frozenset(
    """
    a about above after again against all also am an and any are aren't as at be because been
    before being below between both but by can can't cannot could couldn't did didn't do does
    doesn't doing don't down during each few for from further get got gonna had hadn't has
    hasn't have haven't having he he'd he'll he's her here here's hers herself him himself his
    how how's i i'd i'll i'm i've if in into is isn't it it's its itself just kinda know let's
    like lol me more most much mustn't my myself no nor not now of off ok okay on once only or
    other ought our ours ourselves out over own really same she she'd she'll she's should
    shouldn't so some such than that that's the their theirs them themselves then there there's
    these they they'd they'll they're they've thing things think this those through to too
    under until up very want was wasn't we we'd we'll we're we've were weren't what what's
    when when's where where's which while who who's whom why why's will with won't would
    wouldn't yeah yes you you'd you'll you're you've your yours yourself yourselves hey hi
    hello haha hmm okay sure still even ever going gotta wanna today tomorrow yesterday
    aaj kal hai hain tha thi the ho hoga hogi kya kyu kyun kaise kaisa kaisi main mein mai mujhe
    mera meri mere tum tumhe tumhara tumhari aap aapka hum humne yeh ye woh wo voh nahi nahin
    haan han bhi toh to se ka ki ke ko par pe aur ya bas abhi kuch sab bahut bohot acha accha
    achha theek thik yaar bhai arre ab jab tab phir fir kar karna kiya raha rahi rahe gaya gayi
    """.split()
)


def terms(text: str, limit: int = 16) -> list[str]:
    """Content words worth searching for, in order, without duplicates."""
    seen: list[str] = []
    for raw in _WORD.findall(text.casefold()):
        word = raw.strip("'")
        if len(word) < 3 or word in STOPWORDS or word in seen:
            continue
        seen.append(word)
        if len(seen) >= limit:
            break
    return seen


def fts_query(words: list[str]) -> str:
    """An FTS5 query matching any of the words. User text is never FTS syntax."""
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words)


def when(due: date, today: date) -> str:
    days = (due - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    if -13 <= days < 0:
        return f"{-days} days ago"
    if 1 < days <= 6:
        return f"on {due:%A}"
    return f"on {due:%-d %B}"


@dataclass
class _Candidate:
    ref: str
    score: float
    text: str
    vividness: str
    names: list[str]
    keys: list[str]
    direct: bool  # matched this message, so even a faint memory may surface
    opener: bool = False


@dataclass
class Board:
    items: list[BoardItem] = field(default_factory=list)
    elapsed_ms: float = 0.0

    @property
    def refs(self) -> list[str]:
        return [i.ref for i in self.items if i.ref]


class Recall:
    def __init__(self, memory: Memory, *, budget: float = BUDGET_SECONDS) -> None:
        self._memory = memory
        self._budget = budget
        self.timings_ms: deque[float] = deque(maxlen=500)

    async def board(
        self,
        persona_id: str,
        message: str,
        *,
        recent: list[str],
        now: datetime,
        today: date,
        first_message: bool,
        closeness: Closeness = "friendly",
    ) -> Board:
        started = time.monotonic()

        def out_of_time() -> bool:
            return time.monotonic() - started > self._budget

        found: dict[str, _Candidate] = {}

        def add(c: _Candidate) -> None:
            old = found.get(c.ref)
            if old is None:
                found[c.ref] = c
            else:
                old.score += c.score
                old.direct = old.direct or c.direct
                old.opener = old.opener or c.opener

        words = terms(message)
        for note, relevance in await self._memory.search(persona_id, fts_query(words), limit=12):
            add(self._note(note, _norm(relevance), now, direct=True))

        if not out_of_time():
            earlier = [w for w in terms(" ".join(recent)) if w not in words]
            for note, relevance in await self._memory.search(
                persona_id, fts_query(earlier), limit=6
            ):
                add(self._note(note, 0.5 * _norm(relevance), now, direct=False))

        if not out_of_time():
            folded = message.casefold()
            mentioned = [
                e.id
                for e in await self._memory.entities(persona_id)
                if any(_mentions(folded, n) for n in (e.name, *e.aliases))
            ]
            for note in await self._memory.notes_about(persona_id, mentioned):
                add(self._note(note, 0.4, now, direct=True))

        if not out_of_time():
            # Spreading activation, one hop: what this message brought up lights up other
            # memories about the same people, a little ("how's Priya?" -> her move to Pune).
            seeds = {
                int(c.ref.split(":")[1]): c.score
                for c in found.values()
                if c.direct and c.ref.startswith("note:")
            }
            linked = await self._memory.entity_ids_for(list(seeds))
            if linked:
                lift = SPREAD * max(seeds.values())
                for note in await self._memory.notes_about(persona_id, linked):
                    if note.id not in seeds:
                        # Only the inherited share: never more than what lit it up.
                        linked_note = self._note(note, 0.0, now, direct=False)
                        linked_note.score = lift * (0.3 + 0.7 * min(note.activation(now), 1.0))
                        add(linked_note)

        if not out_of_time():
            for thread in await self._memory.threads(persona_id, ("open",)):
                c = self._thread(thread, set(words), now, today, first_message)
                if c is not None:
                    add(c)

        if not out_of_time():
            for note in await self._memory.pinned(persona_id):
                add(self._note(note, 0.2, now, direct=False))

        board = Board(items=_choose(list(found.values()), closeness))
        board.elapsed_ms = (time.monotonic() - started) * 1000
        self.timings_ms.append(board.elapsed_ms)
        return board

    def _note(self, note: Note, relevance: float, now: datetime, *, direct: bool) -> _Candidate:
        # How strongly it's held right now: faded memories need a stronger cue to win.
        held = min(note.activation(now), 1.0)
        vivid = vividness_of(held)
        text = note.gist
        if vivid == "vivid" and note.detail:
            text = f"{note.gist} ({note.detail})"
        return _Candidate(
            ref=f"note:{note.id}",
            score=(relevance + 0.3 * note.salience) * (0.3 + 0.7 * held),
            text=text,
            vividness=vivid,
            names=[n.casefold() for n in note.names if n],
            keys=_keys(note.gist),
            direct=direct,
        )

    def _thread(
        self, thread: Thread, words: set[str], now: datetime, today: date, first: bool
    ) -> _Candidate | None:
        overlap = len(words & set(terms(thread.summary)))
        ready = thread.ready(today, now)
        soon = (
            thread.status == "open"
            and thread.due_on is not None
            and today < thread.due_on <= today + timedelta(days=1)
        )
        if not (ready or soon or overlap):
            return None
        if ready and thread.due_on == today:
            text = f"{thread.summary} (that's today; you don't know yet how it's going)"
        elif ready:
            ago = when(thread.due_on, today)
            text = f"{thread.summary} (that was {ago}; you don't know how it went)"
        elif thread.due_on is not None:
            text = f"{thread.summary} ({when(thread.due_on, today)})"
        else:
            text = thread.summary
        vivid = "vivid" if now - thread.created_at < timedelta(days=14) else "hazy"
        return _Candidate(
            ref=f"thread:{thread.id}",
            score=0.6 * ready + 0.3 * soon + 0.4 * min(overlap, 2),
            text=text,
            vividness=vivid,
            names=[],
            keys=_keys(thread.summary),
            direct=overlap > 0,
            opener=ready and first,
        )


def _norm(relevance: float) -> float:
    return relevance / (1.0 + relevance)


def _mentions(folded: str, name: str) -> bool:
    name = name.casefold().strip()
    return bool(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded) is not None


def _keys(text: str) -> list[str]:
    """Distinctive words that, if the reply uses them, suggest the memory came up."""
    return [w for w in terms(text) if len(w) >= 5][:5]


# How many memories the character may bring up unprompted, and how blurry they may be,
# by how close the friendship is. Things they mention themselves, and follow-ups on what
# they shared, are never held back.
_UNPROMPTED = {
    "new": (1, {"vivid"}),
    "friendly": (1, {"vivid", "hazy"}),
    "close": (2, {"vivid", "hazy"}),
}


def _choose(candidates: list[_Candidate], closeness: Closeness = "friendly") -> list[BoardItem]:
    # A faint memory only surfaces when this very message points at it.
    usable = [c for c in candidates if c.vividness != "faint" or c.direct]
    usable.sort(key=lambda c: c.score, reverse=True)
    cap, allowed = _UNPROMPTED[closeness]
    kept: list[_Candidate] = []
    unprompted = 0
    for c in usable:
        if not c.direct and c.ref.startswith("note:"):
            if c.vividness not in allowed or unprompted >= cap:
                continue
            unprompted += 1
        kept.append(c)
    usable = kept
    picked = usable[:BOARD_SIZE]
    opener = next((c for c in usable if c.opener), None)
    if opener is not None and opener not in picked:
        picked = [*picked[: BOARD_SIZE - 1], opener]
    return [
        BoardItem(text=c.text, vividness=c.vividness, ref=c.ref, names=c.names, keys=c.keys)
        for c in picked
    ]


def used_refs(board: list[BoardItem], reply: str) -> list[str]:
    """Which board items the reply actually brought up. Conservative on purpose: a miss
    costs little, while a false match would refresh a memory that wasn't used."""
    folded = reply.casefold()
    used: list[str] = []
    for item in board:
        if not item.ref:
            continue
        named = any(_mentions(folded, n) for n in item.names)
        hits = sum(_mentions(folded, k) for k in item.keys)
        if named or hits >= 2 or (hits == 1 and len(item.keys) == 1):
            used.append(item.ref)
    return used
