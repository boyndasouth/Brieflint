"""C3 on real opinion text (recorded): correct quotes pass, one swapped word warns (D14).

Random passages (fixed seed) from the recorded fixture opinions. A false alarm on a correct quote
is the worst outcome, so every unchanged passage must pass.
"""

import json
import random

import pytest
from conftest import RECORDED

from brieflint.opinion_text import from_slim, ordered, slim_row
from brieflint.quotes import check_quote, tokenize

SAMPLES = 40


def _cases() -> dict[int, list]:
    cases = {}
    for path in sorted((RECORDED / "opinions").glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        ops = [from_slim(d["cluster_id"], slim_row(r)) for r in d["json"]["results"]]
        cases[d["cluster_id"]] = ordered([o for o in ops if o is not None])
    if not cases:
        pytest.skip("no recorded opinions")
    return cases


def _passages(seed: int, n_words: int = 15):
    rng = random.Random(seed)
    cases = _cases()
    for _ in range(SAMPLES):
        cid = rng.choice(sorted(cases))
        op = cases[cid][0]
        toks = tokenize(op.text)
        i = rng.randrange(0, len(toks) - n_words)
        yield cases[cid], op.text[toks[i].start : toks[i + n_words - 1].end], toks[i : i + n_words]


def test_unchanged_passages_always_pass():
    for opinions, passage, _ in _passages(seed=11):
        o = check_quote(passage, opinions, "u")
        assert o.signal == "quote_ok", passage
        assert o.finding.evidence.verified


def test_one_swapped_word_is_a_near_miss():
    rng = random.Random(5)
    for opinions, passage, toks in _passages(seed=12):
        k = rng.randrange(2, len(toks) - 2)
        changed = (
            passage[: toks[k].start - toks[0].start]
            + "zqxwv"
            + passage[toks[k].end - toks[0].start :]
        )
        o = check_quote(changed, opinions, "u")
        assert o.signal == "quote_near_miss", (passage, o.signal)
        replaced = [d for d in o.finding.quote.diff if d.op == "replace"]
        assert ["".join(ch for ch in d.brief if ch.isalnum()) for d in replaced] == ["zqxwv"]
