"""Embeddings for associative recall: finding a memory by meaning, not shared words.

"That thing tomorrow" and "the interview" share no keywords; their embeddings are close.
Embeddings are computed locally (memory text never leaves the machine for this) with a
small multilingual model through fastembed, an optional extra:

    uv sync --extra embeddings

Without it, recall is keyword-only and everything else works the same. The model is
downloaded once (about 67 MB) into the data directory on first use.

The default, BAAI/bge-small-en-v1.5, was chosen with `python -m chatty.evals.recall_bench`
(2026-10-17): with its firing rule it found 8 of 16 indirect cues that keywords found 2 of,
with no wrong notes and no false alarms. A multilingual model found as many but recalled
the wrong note for Romanized Hinglish, which neither model really understands; a wrong
"oh wait, that reminds me" is worse than none.

Vectors are stored per note with the model name and the note revision they describe;
a note edited, blurred or written by a different model is simply embedded again. Search
is a brute-force cosine over one character's notes, which stays a few milliseconds for
the thousands of notes a personal companion collects.
"""

import array
import asyncio
import hashlib
import logging
import math
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from chatty.store import Store

log = logging.getLogger(__name__)

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"


@dataclass(frozen=True)
class Rule:
    """When a nearest note counts as recalled. Similarities aren't comparable across
    models: bge scores everything around 0.5, so for it the lead over the runner-up
    (with `floor` standing in when there's no runner-up) is what separates a real match."""

    min_similarity: float
    min_lead: float
    floor: float = 0.0

    def fires(self, best: float, runner_up: float | None) -> bool:
        lead = best - max(runner_up if runner_up is not None else 0.0, self.floor)
        return best >= self.min_similarity and lead >= self.min_lead


RULES: dict[str, Rule] = {
    "BAAI/bge-small-en-v1.5": Rule(0.55, 0.08, floor=0.50),
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": Rule(0.40, 0.0),
    "hash-trigram-256": Rule(0.35, 0.05),
}
_FALLBACK_RULE = Rule(0.5, 0.08, floor=0.45)


def rule_for(model: str) -> Rule:
    return RULES.get(model, _FALLBACK_RULE)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Unit-length vectors, one per text. Blocking: call it from a worker thread."""
        ...


class LocalEmbedder:
    """fastembed (ONNX) on the CPU. The model loads lazily on first use."""

    def __init__(self, model: str = DEFAULT_MODEL, *, cache_dir: Path | None = None) -> None:
        self.name = model
        self._cache_dir = cache_dir
        self._model = None

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            from fastembed import TextEmbedding

            log.info("loading embedding model %s", self.name)
            self._model = TextEmbedding(
                self.name, cache_dir=str(self._cache_dir) if self._cache_dir else None
            )
        return [_unit(list(map(float, v))) for v in self._model.embed(texts)]


class HashEmbedder:
    """Deterministic character-trigram hashing. Not semantic: for tests and for running
    the pipeline without the model. Similar spellings land close, synonyms don't."""

    name = "hash-trigram-256"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * 256
            for word in re.findall(r"\w+", text.casefold()):
                padded = f" {word} "
                for i in range(len(padded) - 2):
                    h = int.from_bytes(hashlib.blake2s(padded[i : i + 3].encode()).digest()[:4])
                    vec[h % 256] += 1.0
            out.append(_unit(vec))
        return out


def available() -> bool:
    try:
        import fastembed  # noqa: F401
    except ImportError:
        return False
    return True


def build(setting: str, data_dir: Path) -> Embedder | None:
    """'auto' uses the local model when installed; 'off' disables; 'hash' is the test
    stand-in; anything else names a fastembed model."""
    if setting == "off":
        return None
    if setting == "hash":
        return HashEmbedder()
    if not available():
        if setting != "auto":
            log.warning("embeddings requested but fastembed isn't installed; keyword recall only")
        return None
    model = DEFAULT_MODEL if setting in ("auto", "local") else setting
    return LocalEmbedder(model, cache_dir=data_dir / "models")


def _unit(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> array.array:
    values = array.array("f")
    values.frombytes(blob)
    return values


def note_text(gist: str, detail: str, names: str | None) -> str:
    parts = [gist, detail, (names or "").replace("\t", ", ")]
    return ". ".join(p for p in parts if p)


class Vectors:
    """Note embeddings for one store, kept in step with note revisions."""

    def __init__(self, store: Store, embedder: Embedder) -> None:
        self._store = store
        self.embedder = embedder

    async def index(self, persona_id: str, *, limit: int = 256) -> int:
        """Embed notes that have no vector for this model and revision. Returns how many."""
        model = self.embedder.name

        def stale(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT n.id, n.revision, n.gist, n.detail, "
                "(SELECT group_concat(e.name, char(9)) FROM note_entities ne "
                " JOIN entities e ON e.id = ne.entity_id WHERE ne.note_id = n.id) AS names "
                "FROM notes n LEFT JOIN note_vectors v ON v.note_id = n.id "
                "WHERE n.persona_id = ? AND (v.note_id IS NULL OR v.model != ? "
                "OR v.revision != n.revision) LIMIT ?",
                (persona_id, model, limit),
            ).fetchall()

        rows = await self._store.run(stale)
        if not rows:
            return 0
        texts = [note_text(r["gist"], r["detail"], r["names"]) for r in rows]
        vectors = await asyncio.to_thread(self.embedder.embed, texts)

        def save(conn: sqlite3.Connection) -> None:
            for row, vec in zip(rows, vectors, strict=True):
                conn.execute(
                    "INSERT INTO note_vectors(note_id, model, revision, vec) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(note_id) DO UPDATE SET model = excluded.model, "
                    "revision = excluded.revision, vec = excluded.vec",
                    (row["id"], model, row["revision"], _pack(vec)),
                )

        await self._store.run(save)
        return len(rows)

    async def query_vector(self, text: str) -> list[float]:
        return (await asyncio.to_thread(self.embedder.embed, [text]))[0]

    async def nearest(
        self, persona_id: str, query: list[float], *, limit: int = 5
    ) -> list[tuple[int, float]]:
        """(note id, cosine similarity), most similar first."""
        model = self.embedder.name

        def load(conn: sqlite3.Connection):
            return conn.execute(
                "SELECT v.note_id, v.vec FROM note_vectors v JOIN notes n ON n.id = v.note_id "
                "WHERE n.persona_id = ? AND v.model = ?",
                (persona_id, model),
            ).fetchall()

        rows = await self._store.run(load)
        if not rows:
            return []
        try:
            import numpy as np

            matrix = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32)
            matrix = matrix.reshape(len(rows), -1)
            scores = matrix @ np.asarray(query, dtype=np.float32)
            order = np.argsort(-scores)[:limit]
            return [(rows[i]["note_id"], float(scores[i])) for i in order]
        except ImportError:
            scored = [
                (r["note_id"], sum(a * b for a, b in zip(_unpack(r["vec"]), query, strict=False)))
                for r in rows
            ]
            return sorted(scored, key=lambda s: s[1], reverse=True)[:limit]
