"""C4 cascade and verdict rules (DECISIONS D21, D22, D25). Offline: recorded opinions, an NLI
stub and faked LLM answers."""

import pytest
from conftest import recorded_opinions
from test_llm import answer, fake
from test_nli import StubNLI

from brieflint.claims import Claim
from brieflint.nli import NLIScore
from brieflint.opinion_text import _build, slim_row
from brieflint.proposition import (
    PropositionContext,
    check_claim,
    key_term_hits,
    key_terms,
    skipped,
)
from brieflint.verdict import decide

FISHOFF = 205969
URL = "https://www.courtlistener.com/opinion/205969/fishoff-v-coty-inc/"
MISATTRIBUTED = (
    "A district court must award attorney's fees to the prevailing party whenever a claim fails "
    "on the merits."
)
TRUE_HOLDING = (
    "The fact that a legal theory is a long-shot does not necessarily mean it is sanctionable."
)
LONG_SHOT_QUOTE = (
    "The fact that a legal theory is a long-shot does not necessarily mean it is sanctionable."
)


@pytest.fixture
def opinions():
    rows = [s for s in (slim_row(r) for r in recorded_opinions(FISHOFF)["json"]["results"]) if s]
    return _build(FISHOFF, rows)


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")


def claim(text=MISATTRIBUTED, strong=True, signal="plain"):
    return Claim(
        "c1", text, strong, signal, "See" if signal == "plain" else "Cf.", "previous_sentence"
    )


ENTAILS = NLIScore(0.95, 0.03, 0.02)
CONTRADICTS = NLIScore(0.02, 0.08, 0.9)
NEUTRAL = NLIScore(0.1, 0.8, 0.1)


def p_id_of(opinions, ctx_claim):
    """Run retrieval the way check_claim does, to name a passage in a faked answer."""
    from brieflint.passages import retrieve, split_case

    top = retrieve(ctx_claim.text, split_case(opinions))
    return next(p.id for p in top if "long-shot does not necessarily" in p.text)


def shown_evidence_is_verified(outcome):
    f = outcome.finding
    if f.proposition and f.proposition.passage_text:
        assert f.evidence is not None and f.evidence.verified
    if f.evidence is not None:
        assert f.evidence.verified


# --- NLI stage ----------------------------------------------------------------------------------


async def test_nli_entailment_passes_without_the_llm(opinions, groq):
    complete = fake()
    ctx = PropositionContext(StubNLI({"long-shot": ENTAILS}), privacy_mode=False, complete=complete)
    o = await check_claim(claim(TRUE_HOLDING), "Fishoff", opinions, URL, ctx)
    assert (o.signal, o.finding.status, o.finding.stage) == ("prop_supported", "pass", "nli")
    assert o.finding.confidence == 0.95
    assert complete.calls == []
    shown_evidence_is_verified(o)
    assert o.finding.proposition.passage_text


async def test_nli_contradiction_goes_to_the_llm_to_confirm(opinions, groq):
    c = claim("A long-shot legal theory is always sanctionable.")
    complete = fake(answer("contradicts", p_id_of(opinions, c), "does not necessarily mean"))
    ctx = PropositionContext(StubNLI({"long-shot": CONTRADICTS}), False, complete=complete)
    o = await check_claim(c, "Fishoff", opinions, URL, ctx)
    assert (o.signal, o.finding.stage) == ("prop_contradicted", "llm")
    assert decide("full", [o]) == "problem"
    assert len(complete.calls) == 1
    shown_evidence_is_verified(o)


# --- privacy mode (D25 item 4) -------------------------------------------------------------


async def test_privacy_mode_makes_no_llm_call(opinions, groq):
    complete = fake(answer())
    ctx = PropositionContext(StubNLI({"always": CONTRADICTS}), privacy_mode=True, complete=complete)
    o = await check_claim(
        claim("A long-shot legal theory is always sanctionable."), "F", opinions, URL, ctx
    )
    assert (o.signal, o.finding.stage) == ("prop_contradicted_weak", "nli")  # NLI only: warning
    assert decide("full", [o]) == "warning"
    o = await check_claim(claim(), "F", opinions, URL, ctx)
    assert o.signal == "prop_uncertain"
    assert decide("full", [o]) == "unverifiable"
    assert complete.calls == []
    assert ctx.judge_stats.calls == {}


# --- LLM verdicts (D22 table) ------------------------------------------------------------------


async def test_contradiction_with_weak_ownership_or_signal_is_a_warning(opinions, groq):
    c = claim("A long-shot legal theory is always sanctionable.", strong=False)
    pid = p_id_of(opinions, c)
    for cl in (c, claim(c.text, signal="weak")):
        ctx = PropositionContext(
            None, False, complete=fake(answer("contradicts", pid, "does not necessarily mean"))
        )
        o = await check_claim(cl, "F", opinions, URL, ctx)
        assert o.signal == "prop_contradicted_weak"
        assert decide("full", [o]) == "warning"


async def test_not_addressed_with_zero_key_term_hits_is_a_problem(opinions, groq):
    ctx = PropositionContext(StubNLI(), False, complete=fake(answer("not_addressed", "none", "")))
    o = await check_claim(claim(), "Fishoff", opinions, URL, ctx)
    assert (o.signal, o.finding.status) == ("prop_not_addressed_confirmed", "fail")
    assert decide("full", [o]) == "problem"
    terms = {t.term: t.hits for t in o.finding.proposition.key_terms}
    assert terms == {"attorney fee": 0, "prevailing party": 0}
    # The evidence is the verified absence of the key terms; no opinion passage is quoted.
    assert o.finding.evidence.verified and "None found" in o.finding.evidence.snippet
    assert o.finding.proposition.passage_text == ""


async def test_not_addressed_stays_a_warning_otherwise(opinions, groq, monkeypatch):
    na = answer("not_addressed", "none", "")
    # One key term occurs in the opinion ("sanction").
    o = await check_claim(
        claim("A prevailing party may recover attorney's fees as a sanction."),
        "F",
        opinions,
        URL,
        PropositionContext(None, False, complete=fake(na)),
    )
    assert o.signal == "prop_not_addressed" and decide("full", [o]) == "warning"
    # Weak ownership.
    o = await check_claim(
        claim(strong=False), "F", opinions, URL, PropositionContext(None, False, complete=fake(na))
    )
    assert o.signal == "prop_not_addressed"
    # Switched off.
    monkeypatch.setenv("C4_NOT_ADDRESSED_PROBLEM", "off")
    o = await check_claim(
        claim(), "F", opinions, URL, PropositionContext(None, False, complete=fake(na))
    )
    assert o.signal == "prop_not_addressed"


async def test_one_absent_key_term_is_enough_but_none_is_not(opinions, groq):
    """D33: MIN_KEY_TERMS = 1. A claim with no key term at all stays a warning."""
    na = answer("not_addressed", "none", "")
    o = await check_claim(
        claim("The defendant is entitled to qualified immunity."),
        "F",
        opinions,
        URL,
        PropositionContext(None, False, complete=fake(na)),
    )
    assert [(t.term, t.hits) for t in o.finding.proposition.key_terms] == [
        ("qualified immunity", 0)
    ]
    assert o.signal == "prop_not_addressed_confirmed" and decide("full", [o]) == "problem"
    o = await check_claim(
        claim("The court must decide the motion quickly."),
        "F",
        opinions,
        URL,
        PropositionContext(None, False, complete=fake(na)),
    )
    assert o.signal == "prop_not_addressed" and decide("full", [o]) == "warning"


async def test_background_signal_not_addressed_has_no_effect(opinions, groq):
    ctx = PropositionContext(None, False, complete=fake(answer("not_addressed", "none", "")))
    o = await check_claim(claim(signal="weak"), "F", opinions, URL, ctx)
    assert o.signal == "prop_not_checked"


async def test_unverified_evidence_is_never_shown(opinions, groq):
    c = claim("A long-shot legal theory is always sanctionable.")
    ctx = PropositionContext(
        None,
        False,
        complete=fake(answer("contradicts", p_id_of(opinions, c), "words the opinion never used")),
    )
    o = await check_claim(c, "F", opinions, URL, ctx)
    assert (o.signal, o.finding.status) == ("prop_unverified", "unknown")
    assert o.finding.evidence is None and o.finding.proposition.passage_text == ""
    assert ctx.judge_stats.downgrades == {"evidence_unverified": 1}
    assert decide("full", [o]) == "unverifiable"


async def test_llm_failure_falls_back_to_the_nli_hint_or_unknown(opinions, groq):
    c = claim("A long-shot legal theory is always sanctionable.")
    ctx = PropositionContext(StubNLI({"always": CONTRADICTS}), False, complete=fake(fail=("groq",)))
    assert (await check_claim(c, "F", opinions, URL, ctx)).signal == "prop_contradicted_weak"
    ctx = PropositionContext(StubNLI(), False, complete=fake(fail=("groq",)))
    assert (await check_claim(c, "F", opinions, URL, ctx)).signal == "prop_uncertain"


def test_contrary_and_no_claim_are_not_checked_and_reference_gets_nothing():
    contrary = Claim("c1", "", False, "contrary", "But see", None, "contrary")
    assert skipped(contrary).signal == "prop_not_checked"
    assert decide("full", [skipped(contrary)]) != "problem"
    assert skipped(Claim("c1", "", False, "plain", "", None, "reference")) is None
    assert skipped(claim()) is None


# --- D22 key terms ----------------------------------------------------------------------------


def test_key_terms_rule():
    # Fishoff (fixture 3): only real legal terms; "claim fail" and "award attorney" are gone.
    assert key_terms(MISATTRIBUTED) == ["attorney fee", "prevailing party"]
    # Possessives and plurals fold together.
    assert key_terms("The district court's rulings on attorneys' fees") == ["attorney fee"]
    assert key_terms("An attorney's fee award") == ["attorney fee"]
    # Longest phrase wins; a distinctive single word counts; generic words never do.
    assert key_terms("A breach of fiduciary duty claim fails.") == ["fiduciary duty"]
    assert key_terms("Under Rule 11, a court may sanction an attorney.") == ["sanction"]
    assert key_terms("The Supreme Court held that the claim fails.") == []
    assert key_terms("The party's fees and costs.") == []
    # Sentence punctuation ends a phrase.
    assert key_terms("He was the prevailing. Party lines held.") == []


def test_generic_words_are_never_single_key_terms():
    from brieflint.legal_terms import GENERIC, LEGAL_WORDS

    assert not GENERIC & set(LEGAL_WORDS)
    for w in ("claim", "court", "fail", "party", "fee", "attorney", "award", "merit"):
        assert key_terms(f"The {w} matters.") == []


def test_key_term_hits_count_in_the_opinion_after_the_same_normalization():
    hits = key_term_hits(
        ["attorney fee", "prevailing party"], "Fees to the prevailing parties; attorney's fees."
    )
    assert {h.term: h.hits for h in hits} == {"attorney fee": 1, "prevailing party": 1}
