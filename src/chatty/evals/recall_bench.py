"""Does associative recall find what keywords miss, without false alarms?

    uv run python -m chatty.evals.recall_bench [--model hash|<fastembed model>]

A fixed set of remembered notes and cues. Each cue either refers to one note
indirectly (no shared keyword, or only a loose one) or refers to nothing remembered.
For keyword search (FTS5, as recall uses it) and for embeddings, it reports how many
indirect cues find the right note, and at which similarity thresholds unrelated cues
start to match something. Runs locally; no model API calls.
"""

import argparse
import asyncio
import tempfile
from pathlib import Path

from chatty import embeddings
from chatty.memory import Memory, reindex_note
from chatty.recall import fts_query, terms
from chatty.store import Store

NOTES = [
    "Has a backend job interview at Razorpay on Thursday; nervous about system design",
    "Sister Priya is moving to Pune next month",
    "Started learning guitar; steel strings hurt their fingertips",
    "Their dog Bruno is getting old and sleeps most of the day",
    "Training for a 10k run in December",
    "Grandmother is in hospital after a fall",
    "Hates mornings and survives on filter coffee",
    "Broke up with their boyfriend Arjun in September",
    "Saving up to buy a used Royal Enfield motorcycle",
    "Learning to cook dal makhani like their mother makes it",
    "Final year exams in thermodynamics coming up",
    "Wants to visit Japan in spring to see cherry blossoms",
]

# (cue, index of the note it refers to, or None)
CUES = [
    ("wish me luck for the big meeting with the hiring panel tomorrow", 0),
    ("the company called me back for a second round!", 0),
    ("my sis is packing boxes all week, it's chaos", 1),
    ("my fingers are finally getting calluses from practice", 2),
    ("the old boy just snored through the whole thunderstorm", 3),
    ("did 8 km today without stopping, almost race ready", 4),
    ("visited nani in the ward today, she's recovering slowly", 5),
    ("need my caffeine before i can function", 6),
    ("saw my ex at the mall today, so awkward", 7),
    ("checked the classifieds for bikes again, prices are crazy", 8),
    ("finally got the lentils creamy, almost like mom's", 9),
    ("entropy is going to be the death of me", 10),
    ("found cheap flights to tokyo for april", 11),
    ("kal interview hai, bahut tension ho raha hai", 0),
    ("didi ki shifting chal rahi hai, ghar khaali ho gaya", 1),
    ("aaj chai ke bina din shuru hi nahi hua", 6),
    # Nothing remembered: should match nothing.
    ("what's your favourite colour?", None),
    ("lol that meme you sent was hilarious", None),
    ("it's raining so hard here", None),
    ("tell me a fun fact about owls", None),
    ("i'm bored, entertain me", None),
    ("watched a really good movie last night", None),
]


async def run(model: str) -> None:
    embedder = embeddings.build(model, Path(tempfile.gettempdir()))
    if embedder is None:
        raise SystemExit("fastembed isn't installed: uv sync --extra embeddings")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "bench.sqlite3")
        memory = Memory(store)

        def seed(conn):
            for i, gist in enumerate(NOTES, start=1):
                conn.execute(
                    "INSERT INTO notes(id, persona_id, kind, origin, gist, created_at, updated_at)"
                    " VALUES (?, 'bench', 'fact', 'user_said', ?, '2026-10-01', '2026-10-01')",
                    (i, gist),
                )
                reindex_note(conn, i)

        await store.run(seed)
        vectors = embeddings.Vectors(store, embedder)
        await vectors.index("bench")

        keyword_hits, results = 0, []
        for cue, target in CUES:
            found = [n.id for n, _ in await memory.search("bench", fts_query(terms(cue)), limit=3)]
            keyword_hits += target is not None and (target + 1) in found
            nearest = await vectors.nearest("bench", await vectors.query_vector(cue), limit=2)
            (note_id, sim), (_, runner_up) = nearest[0], nearest[1]
            results.append((cue, target, note_id - 1, sim, sim - runner_up))
        store.close()

    related = [r for r in results if r[1] is not None]
    unrelated = [r for r in results if r[1] is None]
    print(f"model: {embedder.name}")
    print(f"keywords: {keyword_hits}/{len(related)} indirect cues found the right note\n")
    print("threshold  margin   right note   wrong note   false alarms (unrelated)")
    for t in (0.25, 0.30, 0.35, 0.40):
        for m in (0.0, 0.05, 0.08):
            fires = lambda sim, gap, t=t, m=m: sim >= t and gap >= m  # noqa: E731
            right = sum(1 for _, tg, got, sim, gap in related if fires(sim, gap) and got == tg)
            wrong = sum(1 for _, tg, got, sim, gap in related if fires(sim, gap) and got != tg)
            alarms = sum(1 for *_, sim, gap in unrelated if fires(sim, gap))
            print(
                f"   {t:.2f}     {m:.2f}      {right:>2}/{len(related)}"
                f"         {wrong:>2}            {alarms}/{len(unrelated)}"
            )
    rule = embeddings.rule_for(embedder.name)
    right = sum(1 for _, tg, got, sim, gap in related if rule.fires(sim, sim - gap) and got == tg)
    wrong = sum(1 for _, tg, got, sim, gap in related if rule.fires(sim, sim - gap) and got != tg)
    alarms = sum(1 for *_, sim, gap in unrelated if rule.fires(sim, sim - gap))
    print(
        f"\nthis model's rule ({rule}): {right}/{len(related)} right, {wrong} wrong, "
        f"{alarms}/{len(unrelated)} false alarms"
    )
    print("\ncue → nearest note (similarity, lead over the next note)")
    for cue, target, got, sim, gap in results:
        mark = "ok " if got == target else ("-- " if target is None else "MISS")
        print(f"  {mark} {sim:.2f} +{gap:.2f}  {cue[:48]:48} → {NOTES[got][:40]}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m chatty.evals.recall_bench")
    parser.add_argument("--model", default="local")
    asyncio.run(run(parser.parse_args().model))


if __name__ == "__main__":
    main()
