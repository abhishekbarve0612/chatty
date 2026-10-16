import pytest

from chatty.markup import MarkupParser, Piece, render, strip_thoughts


def parse_in_chunks(text: str, size: int) -> list[Piece]:
    parser = MarkupParser()
    pieces: list[Piece] = []
    for i in range(0, len(text), size):
        pieces += parser.feed(text[i : i + size])
    return pieces + parser.close()


def collapse(pieces: list[Piece]) -> list[tuple[str, str]]:
    """Merge adjacent deltas so results don't depend on chunking."""
    out: list[tuple[str, str]] = []
    for p in pieces:
        if out and p.kind in ("text", "thought") and out[-1][0] == p.kind:
            out[-1] = (p.kind, out[-1][1] + p.text)
        else:
            out.append((p.kind, p.text))
    return out


REPLY = "<pause>(oh. careful.)</pause>\nthat sounds hard 😔\n<split>\nwant to talk?"


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 100])
def test_any_chunking_gives_same_pieces(size):
    assert collapse(parse_in_chunks(REPLY, size)) == [
        ("thought", "(oh. careful.)"),
        ("thought_done", ""),
        ("bubble", ""),
        ("text", "that sounds hard 😔"),
        ("bubble", ""),
        ("text", "want to talk?"),
    ]


def test_reaction_then_words():
    assert collapse(parse_in_chunks("<react>😂</react> stop it", 2)) == [
        ("reaction", "😂"),
        ("bubble", ""),
        ("text", "stop it"),
    ]


def test_unknown_angle_brackets_are_text():
    assert collapse(parse_in_chunks("a <3 b <b>c</b>", 1)) == [
        ("bubble", ""),
        ("text", "a <3 b <b>c</b>"),
    ]


def test_trailing_partial_tag_is_flushed_as_text():
    assert collapse(parse_in_chunks("see you <spl", 4)) == [
        ("bubble", ""),
        ("text", "see you <spl"),
    ]


def test_unclosed_thought_is_closed():
    assert collapse(parse_in_chunks("<pause>hmm", 3)) == [("thought", "hmm"), ("thought_done", "")]


def test_internal_whitespace_kept_trailing_dropped():
    pieces = parse_in_chunks("one\n\ntwo   \n\n", 1)
    assert render(pieces) == "one\n\ntwo"


def test_strip_thoughts_keeps_bubbles():
    assert strip_thoughts(REPLY) == "that sounds hard 😔<split>want to talk?"
