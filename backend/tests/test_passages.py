"""C4 passages and retrieval (DECISIONS D23). Offline: recorded opinions only."""

from conftest import recorded_opinions

from brieflint.evidence import normalize
from brieflint.opinion_text import OpinionText, _build, slim_row
from brieflint.passages import MAX_WORDS, MIN_WORDS, WINDOW, retrieve, split_case, split_opinion

FISHOFF, COOTER = 205969, 112457


def _case(cid: int) -> list[OpinionText]:
    rows = [s for s in (slim_row(r) for r in recorded_opinions(cid)["json"]["results"]) if s]
    return _build(cid, rows)


def _op(text: str, type_: str = "020lead") -> OpinionText:
    return OpinionText(1, 1, type_, "Judge", "html", text)


def test_every_passage_is_opinion_text():
    """Passages are spans of the cleaned text, so evidence can be verified against it."""
    for op in _case(COOTER):
        for p in split_opinion(op):
            assert p.text in op.text


def test_short_paragraphs_merge_and_long_ones_split():
    short = "\n".join(f"Short paragraph number {i} here." for i in range(20))
    ps = split_opinion(_op(short))
    assert all(len(p.text.split()) >= MIN_WORDS for p in ps[:-1])
    long = " ".join(f"w{i}" for i in range(500))
    ps = split_opinion(_op(long))
    assert len(ps) > 1 and all(len(p.text.split()) <= WINDOW for p in ps)
    # Windows overlap, so a sentence across a boundary is whole in one of them.
    assert ps[0].text.split()[-1] in ps[1].text.split()
    assert len(split_opinion(_op(" ".join(["w"] * MAX_WORDS)))) == 1


def test_combined_skipped_when_typed_opinions_exist():
    ops = _case(COOTER)  # lead, concurrence in part, combined
    assert {p.opinion_type for p in split_case(ops)} == {"lead", "concurrence"}


def test_retrieve_ranks_the_quoted_passage_first():
    ps = split_case(_case(FISHOFF))
    top = retrieve(
        "The fact that a legal theory is a long-shot does not necessarily mean it is sanctionable.",
        ps,
    )
    assert [p.id for p in top] == ["P1", "P2", "P3", "P4", "P5"]
    assert normalize("long-shot does not necessarily mean") in normalize(top[0].text)
    assert top[0].score >= top[-1].score


def test_retrieve_nothing_in_common():
    ps = split_case(_case(FISHOFF))
    assert retrieve("zzzz qqqq", ps) == []
    assert retrieve("", ps) == []
    assert retrieve("sanctions", []) == []
