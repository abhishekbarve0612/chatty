"""Incremental parser for the speaker's reply markup.

The speaker writes plain text with three optional tags:

    <pause>short inner thought</pause>   hesitation shown (or hidden) above the reply
    <split>                              starts another chat bubble
    <react>😂</react>                    a reaction instead of (or before) words
    <care>support:mental_health</care>   a signal for the app's care notice; never shown

Chunks arrive at arbitrary boundaries, so anything that could still become a tag is
held back until it can be decided. Unknown tags pass through as literal text.
"""

from dataclasses import dataclass
from typing import Literal

TAGS = ("<pause>", "</pause>", "<split>", "<react>", "</react>", "<care>", "</care>")
_MAX_TAG = max(len(t) for t in TAGS)

PieceKind = Literal["thought", "thought_done", "bubble", "text", "reaction", "care"]


@dataclass(frozen=True)
class Piece:
    kind: PieceKind
    text: str = ""


class MarkupParser:
    def __init__(self) -> None:
        self._buf = ""
        self._mode: Literal["text", "thought", "react", "care"] = "text"
        self._bubble_open = False
        self._pending_ws = ""
        self._react = ""
        self._care = ""
        self._care_return: Literal["text", "thought"] = "text"

    def feed(self, chunk: str) -> list[Piece]:
        self._buf += chunk
        out: list[Piece] = []
        while self._buf:
            lt = self._buf.find("<")
            if lt == -1:
                self._emit(self._buf, out)
                self._buf = ""
                break
            if lt > 0:
                self._emit(self._buf[:lt], out)
                self._buf = self._buf[lt:]
            tag = next((t for t in TAGS if self._buf.startswith(t)), None)
            if tag is not None:
                self._buf = self._buf[len(tag) :]
                self._on_tag(tag, out)
                continue
            if any(t.startswith(self._buf) for t in TAGS) and len(self._buf) < _MAX_TAG:
                break  # could still become a tag; wait for more input
            self._emit("<", out)
            self._buf = self._buf[1:]
        return out

    def close(self) -> list[Piece]:
        out: list[Piece] = []
        if self._buf:
            self._emit(self._buf, out)
            self._buf = ""
        if self._mode == "thought":
            out.append(Piece("thought_done"))
        elif self._mode == "react":
            self._flush_react(out)
        elif self._mode == "care":
            self._flush_care(out)
        self._mode = "text"
        return out

    def _on_tag(self, tag: str, out: list[Piece]) -> None:
        if tag == "<pause>" and self._mode == "text":
            self._mode = "thought"
        elif tag == "</pause>" and self._mode == "thought":
            self._mode = "text"
            out.append(Piece("thought_done"))
        elif tag == "<split>" and self._mode == "text":
            self._bubble_open = False
            self._pending_ws = ""
        elif tag == "<react>" and self._mode == "text":
            self._mode = "react"
            self._react = ""
        elif tag == "</react>" and self._mode == "react":
            self._mode = "text"
            self._flush_react(out)
        elif tag == "<care>" and self._mode in ("text", "thought"):
            # Allowed inside an aside too; the aside resumes after it.
            self._care_return = self._mode
            self._mode = "care"
            self._care = ""
        elif tag == "</care>" and self._mode == "care":
            self._mode = self._care_return
            self._flush_care(out)
        # A tag in the wrong place is dropped rather than shown to the user.

    def _flush_react(self, out: list[Piece]) -> None:
        reaction = self._react.strip()
        if reaction:
            out.append(Piece("reaction", reaction))
        self._react = ""

    def _flush_care(self, out: list[Piece]) -> None:
        signal = self._care.strip()
        if signal:
            out.append(Piece("care", signal[:60]))
        self._care = ""

    def _emit(self, text: str, out: list[Piece]) -> None:
        if self._mode == "thought":
            if text:
                out.append(Piece("thought", text))
            return
        if self._mode == "react":
            self._react += text
            return
        if self._mode == "care":
            self._care += text
            return
        # Bubble text: drop leading whitespace, and hold trailing whitespace until more
        # visible text follows so a bubble never ends in stray newlines.
        if not self._bubble_open:
            text = text.lstrip()
            if not text:
                return
            out.append(Piece("bubble"))
            self._bubble_open = True
        stripped = text.rstrip()
        if not stripped:
            self._pending_ws += text
            return
        out.append(Piece("text", self._pending_ws + stripped))
        self._pending_ws = text[len(stripped) :]


def strip_thoughts(markup: str) -> str:
    """Remove <pause> thoughts, keeping bubble and reaction markup."""
    parser = MarkupParser()
    pieces = parser.feed(markup) + parser.close()
    return render(pieces, include_thoughts=False)


def render(pieces: list[Piece], *, include_thoughts: bool = True) -> str:
    parts: list[str] = []
    thought_open = False
    bubbles = 0
    for piece in pieces:
        if piece.kind == "thought" and include_thoughts:
            if not thought_open:
                parts.append("<pause>")
                thought_open = True
            parts.append(piece.text)
        elif piece.kind == "thought_done" and thought_open:
            parts.append("</pause>")
            thought_open = False
        elif piece.kind == "reaction":
            parts.append(f"<react>{piece.text}</react>")
        elif piece.kind == "bubble":
            if bubbles:
                parts.append("<split>")
            bubbles += 1
        elif piece.kind == "text":
            parts.append(piece.text)
    if thought_open:
        parts.append("</pause>")
    return "".join(parts)
