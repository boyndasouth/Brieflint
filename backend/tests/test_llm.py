"""LLM judge (SPEC §5 contract, DECISIONS D25). Never calls a provider: `complete` is faked."""

import json

import pytest
from conftest import LiveCallError

from brieflint import llm
from brieflint.llm import JudgeStats, PrivacyViolation, check_answer, judge
from brieflint.passages import Passage

PASSAGES = [
    Passage(
        "P1",
        "The fact that a legal theory is a long-shot does not necessarily mean it is sanctionable.",
        1,
        "lead",
        "Pooler",
    ),
    Passage(
        "P2", "We review the denial of sanctions for abuse of discretion.", 1, "lead", "Pooler"
    ),
]


def answer(label="supports", pid="P1", quote="a long-shot does not necessarily mean", why="x"):
    return {"label": label, "passage_id": pid, "evidence_quote": quote, "rationale": why}


def fake(*answers, fail=()):
    """A `complete` that returns the given answers in turn; models in `fail` raise."""
    calls = []
    queue = list(answers)

    async def complete(model, msgs, fmt):
        calls.append((model, msgs, fmt))
        if any(f in model for f in fail):
            raise RuntimeError("429")
        return {
            "choices": [{"message": {"content": json.dumps(queue.pop(0))}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }

    complete.calls = calls
    return complete


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")


# --- answer checks (D25 item 3) -------------------------------------------------------------


def test_verified_quote_in_named_passage():
    r = check_answer(answer(), PASSAGES)
    assert (r.label, r.passage.id, r.downgrade) == ("supports", "P1", None)


def test_passage_id_not_sent_is_downgraded():
    r = check_answer(answer(pid="P7"), PASSAGES)
    assert (r.label, r.downgrade, r.raw_label) == (None, "bad_passage_id", "supports")


def test_quote_not_in_named_passage_is_downgraded():
    # The quote exists, but in P1, not in the passage the model named.
    r = check_answer(answer(pid="P2"), PASSAGES)
    assert (r.label, r.downgrade) == (None, "evidence_unverified")
    r = check_answer(answer(quote="a long-shot is always sanctionable"), PASSAGES)
    assert (r.label, r.downgrade) == (None, "evidence_unverified")
    r = check_answer(answer(label="contradicts", quote=""), PASSAGES)
    assert r.downgrade == "evidence_unverified"


def test_quote_matches_after_normalization():
    r = check_answer(answer(quote="A  LONG-SHOT does not necessarily mean"), PASSAGES)
    assert r.label == "supports"


def test_not_addressed_needs_no_quote_but_a_known_or_no_passage():
    assert check_answer(answer("not_addressed", "none", ""), PASSAGES).label == "not_addressed"
    assert check_answer(answer("not_addressed", "P9", ""), PASSAGES).downgrade == "bad_passage_id"


def test_unknown_label_is_bad_output():
    assert check_answer(answer(label="maybe"), PASSAGES).downgrade == "bad_output"


# --- providers, fallback, privacy (D25 items 1, 2, 4) -----------------------------------------


async def test_groq_first_with_schema_and_passage_enum(groq):
    complete = fake(answer())
    stats = JudgeStats()
    r = await judge(
        "claim", "Fishoff", PASSAGES, privacy_mode=False, stats=stats, complete=complete
    )
    assert (r.label, r.provider) == ("supports", "groq")
    model, msgs, fmt = complete.calls[0]
    assert model == llm.DEFAULT_GROQ_MODEL
    schema = fmt["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["properties"]["passage_id"]["enum"] == ["P1", "P2", "none"]
    assert stats.calls == {"groq": 1} and stats.tokens_in == 100


def test_prompt_has_claim_citation_and_passages_only():
    msgs = llm.messages("THE CLAIM", "Fishoff v. Coty", PASSAGES)
    user = msgs[1]["content"]
    assert "THE CLAIM" in user and "Fishoff v. Coty" in user and "[P2]" in user
    assert len(msgs) == 2


async def test_gemini_fallback_is_off_by_default(groq, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    complete = fake(fail=("groq",))
    stats = JudgeStats()
    r = await judge("c", "X", PASSAGES, privacy_mode=False, stats=stats, complete=complete)
    assert (r.label, r.downgrade) == (None, "provider_error")
    assert [m for m, _, _ in complete.calls] == [llm.DEFAULT_GROQ_MODEL]
    assert stats.failures == {"groq": 1}


async def test_gemini_fallback_when_enabled(groq, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_FALLBACK", "true")
    complete = fake(answer(), fail=("groq",))
    r = await judge("c", "X", PASSAGES, privacy_mode=False, complete=complete)
    assert (r.label, r.provider) == ("supports", "gemini")


async def test_no_key_means_no_call():
    complete = fake(answer())
    r = await judge("c", "X", PASSAGES, privacy_mode=False, complete=complete)
    assert r.label is None and complete.calls == []


async def test_privacy_mode_refuses_any_call(groq):
    complete = fake(answer())
    with pytest.raises(PrivacyViolation):
        await judge("c", "X", PASSAGES, privacy_mode=True, complete=complete)
    assert complete.calls == []


async def test_tests_cannot_reach_a_live_llm(groq):
    """The autouse guard (conftest) replaces the real LiteLLM call."""
    r = await judge("c", "X", PASSAGES, privacy_mode=False)
    assert (r.label, r.downgrade) == (None, "provider_error")
    with pytest.raises(LiveCallError):
        await llm._litellm_complete("m", [], {})


# --- D26: elided quotes ------------------------------------------------------------------------

LONG = Passage(
    "P3",
    "Rule 11 sanctions are a coercive mechanism, available to trial court judges, to enforce "
    "ethical standards upon attorneys appearing before them, while being careful not to rein in "
    "zealous advocacy in any way at all.",
    1,
    "lead",
    "Pooler",
)


def test_prompt_asks_for_one_continuous_span():
    assert "one continuous span, with no ellipses" in llm.SYSTEM


def test_elided_quote_accepted_when_every_piece_is_long_and_in_order_in_the_same_passage():
    ok = "Rule 11 sanctions are a coercive mechanism ... while being careful not to rein in"
    r = check_answer(answer(pid="P3", quote=ok), [*PASSAGES, LONG])
    assert (r.label, r.downgrade) == ("supports", None)
    r = check_answer(answer(pid="P3", quote=ok.replace(" ... ", " … ")), [*PASSAGES, LONG])
    assert r.label == "supports"


def test_elided_quote_with_a_short_piece_is_downgraded():
    short = "Rule 11 sanctions … careful not to rein in zealous advocacy"
    r = check_answer(answer(pid="P3", quote=short), [*PASSAGES, LONG])
    assert (r.label, r.downgrade) == (None, "ellipsis_short")


def test_elided_quote_out_of_order_or_across_passages_is_downgraded():
    backwards = "while being careful not to rein in ... Rule 11 sanctions are a coercive mechanism"
    r = check_answer(answer(pid="P3", quote=backwards), [*PASSAGES, LONG])
    assert (r.label, r.downgrade) == (None, "evidence_unverified")
    across = (
        "The fact that a legal theory is a long-shot ... "
        "We review the denial of sanctions for abuse of discretion"
    )
    r = check_answer(answer(pid="P1", quote=across), [*PASSAGES, LONG])
    assert (r.label, r.downgrade) == (None, "evidence_unverified")


def test_trailing_ellipsis_is_one_continuous_span():
    r = check_answer(answer(quote="a long-shot does not necessarily mean..."), PASSAGES)
    assert r.label == "supports"
