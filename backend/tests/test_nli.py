"""NLI stage (DECISIONS D24). CI never loads the real model: these use a stub, and the real-model
test runs only with BRIEFLINT_NLI_TESTS=1 (and the `nli` extra installed)."""

import os

import pytest

from brieflint import nli
from brieflint.nli import NLIScore


class StubNLI:
    """Fixed scores by keyword, for pipeline tests."""

    name = "stub"

    def __init__(self, table: dict[str, NLIScore] | None = None) -> None:
        self.table = table or {}
        self.calls = 0

    def scores(self, claim: str, passages: list[str]) -> list[NLIScore]:
        self.calls += 1
        for key, score in self.table.items():
            if key in claim:
                return [score for _ in passages]
        return [NLIScore(0.1, 0.8, 0.1) for _ in passages]


def test_nli_off_by_env(monkeypatch):
    nli.get_nli.cache_clear()
    monkeypatch.setenv("BRIEFLINT_NLI", "off")
    try:
        assert nli.get_nli() is None
    finally:
        nli.get_nli.cache_clear()


def test_stub_shape():
    s = StubNLI({"stay": NLIScore(0.9, 0.05, 0.05)})
    assert s.scores("a stay tolls", ["p1", "p2"])[1].entailment == 0.9
    assert s.scores("other", ["p1"])[0].neutral == 0.8


@pytest.mark.skipif(os.environ.get("BRIEFLINT_NLI_TESTS") != "1", reason="opt-in: real NLI model")
def test_real_model_entails_a_quoted_holding():
    model = nli.TransformersNLI(nli.DEFAULT_MODEL, threads=2)
    passage = (
        "We review the denial of sanctions for abuse of discretion. The fact that a legal "
        "theory is a long-shot does not necessarily mean it is sanctionable."
    )
    (yes,) = model.scores("A long-shot legal theory is not necessarily sanctionable.", [passage])
    (no,) = model.scores("Every long-shot legal theory is sanctionable.", [passage])
    assert yes.entailment > 0.8
    assert no.entailment < 0.5
