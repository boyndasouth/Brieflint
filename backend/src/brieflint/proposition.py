"""C4 proposition support: bm25s retrieval -> NLI cross-encoder -> LLM judge (SPEC §5, D19-D25).

For one claim and the opinion text of the case it cites:
1. Split the opinion into passages and retrieve the top 5 (passages.py, D23).
2. NLI (if loaded): entailment >= 0.8 on a passage passes. Contradiction >= 0.8 is only a hint.
3. Otherwise the LLM judge decides, unless privacy mode is on (then: an NLI contradiction is a
   warning, anything else `unknown`). The LLM also confirms an NLI contradiction.
4. Verdict rules (D22): a problem needs the LLM, verified evidence, strong ownership and a plain
   signal; "not addressed" is a problem only if the claim's key terms also have 0 hits in the
   whole opinion. Weak ownership or a Cf./See generally signal caps C4 at a warning.

Evidence-or-nothing: every snippet shown is checked by `evidence.make_evidence` against the
opinion text. If it fails, C4 is `unknown` ("prop_unverified"). Never logs claim or passage text.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

from brieflint.claims import Claim
from brieflint.evidence import (
    make_evidence,
    make_evidence_ordered,
    quote_fragments,
    verify_absent,
)
from brieflint.legal_terms import GENERIC, LEGAL_PHRASES, LEGAL_WORDS
from brieflint.llm import Complete, JudgeResult, JudgeStats, judge, providers
from brieflint.models import Evidence, Finding, KeyTermHits, PropositionDetail, Stage
from brieflint.nli import NLI, NLIScore
from brieflint.opinion_text import OpinionText
from brieflint.outcome import CheckOutcome, Signal
from brieflint.passages import Passage, retrieve, split_case

log = logging.getLogger(__name__)

ENTAIL_PASS = 0.8
CONTRADICT_HINT = 0.8
# D33 (M5 tuning, D29 rule): one key term with 0 hits is enough (was 2 under D22).
MIN_KEY_TERMS = 1

SUPPORTED = "The opinion supports this statement."
CONTRADICTED = "The opinion says otherwise. The cited case does not support this statement."
CONTRADICTED_WEAK = "The opinion may not support this statement. Check the passage."
NOT_ADDRESSED = "Couldn't find where the opinion supports this statement."
NOT_ADDRESSED_CONFIRMED = (
    "The opinion doesn't address this statement. None of its key terms appear anywhere in the "
    "opinion."
)
UNCERTAIN = "Couldn't tell whether the opinion supports this statement."
UNVERIFIED = "Couldn't verify the opinion text behind this result, so it isn't shown."
CONTRARY = "Cited as contrary authority; proposition not checked."
BACKGROUND = "Cited as background (Cf. / See generally); the opinion doesn't state this directly."
NO_CLAIM = "Couldn't tell what statement this citation supports; proposition not checked."
OVER_LIMIT = (
    "Checking limit reached. Try again later. Cases fetched this time are saved, so running the "
    "check again will check more citations."
)
NO_TEXT = "CourtListener has no opinion text for this case; proposition not checked."
FETCH_ERROR = "Couldn't get the opinion from CourtListener; proposition not checked."
NOT_CONFIGURED = "Opinion text isn't available on this server; proposition not checked."

# --- D22 item 2: key terms ---------------------------------------------------------------------

# Key terms come from the fixed lists in legal_terms.py (legal phrases and distinctive legal
# words), matched after folding plurals and possessives. See D22.
_TOKEN = re.compile(r"[a-z][a-z'’]*|\d+|[^\sa-z\d]")
_BREAK = frozenset(".;:!?")  # sentence punctuation ends a phrase match


def _norm_word(w: str) -> str:
    w = w.replace("’", "'")
    if w.endswith("'s"):
        w = w[:-2]
    w = w.rstrip("'")
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"  # parties -> party
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w


def _tokens(text: str) -> list[str | None]:
    """Normalized words; None marks sentence punctuation. Other punctuation is skipped, so
    "self-incrimination" and "fees, to the party" read as plain word sequences."""
    out: list[str | None] = []
    for tok in _TOKEN.findall(text.lower()):
        if tok[0].isalpha():
            out.append(_norm_word(tok))
        elif tok in _BREAK:
            out.append(None)
    return out


def _norm_entry(entry: str) -> tuple[str, ...]:
    return tuple(_norm_word(w) for w in entry.split())


_PHRASES = sorted(
    ((_norm_entry(p), p) for p in LEGAL_PHRASES), key=lambda x: -len(x[0])
)  # longest first, so "fiduciary duty" isn't also counted as "fiduciary"
_WORDS = {_norm_word(w): w for w in LEGAL_WORDS if _norm_word(w) not in GENERIC}


def _find(tokens: list[str | None], seq: tuple[str, ...]) -> list[int]:
    n = len(seq)
    return [i for i in range(len(tokens) - n + 1) if tuple(tokens[i : i + n]) == seq]


def key_terms(claim: str) -> list[str]:
    """D22 (tightened): the claim's legal phrases and distinctive legal words, from the fixed
    lists in legal_terms.py, in base form. Generic words never count on their own."""
    toks = _tokens(claim)
    covered: set[int] = set()
    found: list[tuple[int, str]] = []
    for seq, display in _PHRASES:
        for i in _find(toks, seq):
            span = set(range(i, i + len(seq)))
            if not span & covered:
                covered |= span
                found.append((i, display))
    for i, t in enumerate(toks):
        if t is not None and i not in covered and t in _WORDS:
            covered.add(i)
            found.append((i, _WORDS[t]))
    out: list[str] = []
    for _, display in sorted(found):
        if display not in out:
            out.append(display)
    return out


def key_term_hits(terms: list[str], opinion_text: str) -> list[KeyTermHits]:
    """Occurrences of each term in the opinion, after the same normalization ("attorneys'
    fees" counts for "attorney fee"). evidence.verify_absent checks absence again, more loosely."""
    toks = _tokens(opinion_text)
    return [KeyTermHits(term=t, hits=len(_find(toks, _norm_entry(t)))) for t in terms]


def not_addressed_problem_enabled() -> bool:
    return os.environ.get("C4_NOT_ADDRESSED_PROBLEM", "on").strip().lower() not in (
        "off",
        "0",
        "false",
    )


# --- the cascade -------------------------------------------------------------------------------


@dataclass
class PropositionContext:
    """Per-check settings and counters shared by every C4 call of one document."""

    nli: NLI | None
    privacy_mode: bool
    complete: Complete | None = None  # tests inject recorded responses here
    # D39: the server's public Groq budget (groq_gate.CheckGate); None in the CLI and eval.
    gate: LLMGate | None = None
    judge_stats: JudgeStats = field(default_factory=JudgeStats)
    stages: dict[str, int] = field(default_factory=dict)  # stage that decided -> count
    nli_calls: int = 0

    def decided(self, stage: Stage) -> None:
        self.stages[stage] = self.stages.get(stage, 0) + 1


def not_checked(signal: Signal, claim: str = "") -> CheckOutcome:
    summary = {
        "prop_over_limit": OVER_LIMIT,
        "prop_no_text": NO_TEXT,
        "prop_fetch_error": FETCH_ERROR,
        "prop_not_configured": NOT_CONFIGURED,
    }[signal]
    detail = PropositionDetail(claim=claim) if claim else None
    return CheckOutcome(
        signal, Finding(check="proposition", status="unknown", summary=summary, proposition=detail)
    )


def skipped(claim: Claim) -> CheckOutcome | None:
    """C4 outcome for a claim that isn't checked, or None if it should be checked."""
    if claim.skip == "contrary":
        summary = CONTRARY
    elif claim.skip == "no_claim":
        summary = NO_CLAIM
    elif claim.skip in ("reference", "record"):
        return None  # a "(quoting X)" cite or an Id. of the record gets no C4 finding at all
    else:
        return None
    return CheckOutcome(
        "prop_not_checked", Finding(check="proposition", status="unknown", summary=summary)
    )


def _outcome(
    signal: Signal,
    summary: str,
    claim: Claim,
    *,
    stage: Stage,
    evidence: Evidence | None = None,
    passage: Passage | None = None,
    rationale: str = "",
    label: str = "",
    confidence: float = 0.0,
    terms: list[KeyTermHits] | None = None,
) -> CheckOutcome:
    status = {
        "prop_supported": "pass",
        "prop_contradicted": "fail",
        "prop_not_addressed_confirmed": "fail",
    }.get(signal, "unknown")
    shown = evidence is not None and evidence.verified
    detail = PropositionDetail(
        claim=claim.text,
        passage_text=passage.text if (shown and passage is not None) else "",
        rationale=rationale,
        label=label,  # type: ignore[arg-type]
        opinion_type=passage.opinion_type if passage else "",
        opinion_author=passage.opinion_author if passage else "",
        key_terms=terms or [],
    )
    return CheckOutcome(
        signal,
        Finding(
            check="proposition",
            status=status,  # type: ignore[arg-type]
            summary=summary,
            evidence=evidence if shown else None,
            stage=stage,
            confidence=round(min(max(confidence, 0.0), 1.0), 3),
            proposition=detail,
        ),
    )


def _verified(snippet: str, opinion_text: str, url: str) -> Evidence:
    fragments = quote_fragments(snippet)
    if len(fragments) > 1:  # D26: an elided AI quote, checked piece by piece and in order
        return make_evidence_ordered(fragments, opinion_text, url)
    return make_evidence(snippet, opinion_text, url)


class LLMGate(Protocol):
    """What check_claim needs from groq_gate.CheckGate (D39)."""

    def begin_claim(self) -> None: ...

    def blocked(self) -> bool: ...

    def note(self) -> str | None: ...


def _with_note(o: CheckOutcome, note: str) -> CheckOutcome:
    """D39: say why a claim got no AI review. The signal (and so the verdict) is unchanged."""
    finding = o.finding.model_copy(update={"summary": f"{o.finding.summary} {note}"})
    return CheckOutcome(o.signal, finding)


async def check_claim(
    claim: Claim,
    citation: str,
    opinions: list[OpinionText],
    url: str,
    ctx: PropositionContext,
) -> CheckOutcome:
    """C4 for one claim; with a budget gate, a claim that got no AI review says why (D39)."""
    if ctx.gate is None:
        return await _check_claim(claim, citation, opinions, url, ctx)
    ctx.gate.begin_claim()
    o = await _check_claim(claim, citation, opinions, url, ctx)
    note = ctx.gate.note()
    return _with_note(o, note) if note else o


async def _check_claim(
    claim: Claim,
    citation: str,
    opinions: list[OpinionText],
    url: str,
    ctx: PropositionContext,
) -> CheckOutcome:
    """C4 for one claim against the cited case's opinions (D22 table)."""
    opinion_text = "\n".join(o.text for o in opinions)
    plain = claim.signal == "plain"
    strong = claim.strong and plain
    # Evidence-or-nothing: only passages that verify against the opinion text are used or shown.
    top = [
        p
        for p in retrieve(claim.text, split_case(opinions))
        if make_evidence(p.text, opinion_text, url).verified
    ]

    nli_scores: list[NLIScore] = []
    if ctx.nli is not None and top:
        ctx.nli_calls += 1
        # CPU-bound: run off the event loop so the API stays responsive.
        nli_scores = await asyncio.to_thread(ctx.nli.scores, claim.text, [p.text for p in top])
    best_entail = max(range(len(nli_scores)), key=lambda i: nli_scores[i].entailment, default=None)
    if best_entail is not None and nli_scores[best_entail].entailment >= ENTAIL_PASS:
        p = top[best_entail]
        ev = _verified(p.text, opinion_text, url)
        if not ev.verified:
            ctx.decided("nli")
            return _outcome("prop_unverified", UNVERIFIED, claim, stage="nli")
        ctx.decided("nli")
        return _outcome(
            "prop_supported",
            SUPPORTED,
            claim,
            stage="nli",
            evidence=ev,
            passage=p,
            label="supports",
            confidence=nli_scores[best_entail].entailment,
        )
    hint = max(range(len(nli_scores)), key=lambda i: nli_scores[i].contradiction, default=None)
    nli_contra = (
        hint if hint is not None and nli_scores[hint].contradiction >= CONTRADICT_HINT else None
    )

    use_llm = not ctx.privacy_mode and bool(providers()) and bool(top)
    if use_llm and ctx.gate is not None and ctx.gate.blocked():
        use_llm = False  # D39: Groq is out for the rest of this check
    result: JudgeResult | None = None
    if use_llm:
        result = await judge(
            claim.text,
            citation,
            top,
            privacy_mode=ctx.privacy_mode,
            stats=ctx.judge_stats,
            complete=ctx.complete,
        )

    if result is not None and result.label is not None:
        ctx.decided("llm")
        return _from_judge(result, claim, strong, opinion_text, url)

    # No usable LLM answer: privacy mode, no provider, a failure or a downgrade.
    if result is not None and result.downgrade in ("evidence_unverified", "bad_passage_id"):
        ctx.decided("llm")
        return _outcome("prop_unverified", UNVERIFIED, claim, stage="llm")
    if nli_contra is not None:
        p = top[nli_contra]
        ev = _verified(p.text, opinion_text, url)
        ctx.decided("nli")
        if not ev.verified:
            return _outcome("prop_unverified", UNVERIFIED, claim, stage="nli")
        return _outcome(
            "prop_contradicted_weak",
            CONTRADICTED_WEAK,
            claim,
            stage="nli",
            evidence=ev,
            passage=p,
            label="contradicts",
            confidence=nli_scores[nli_contra].contradiction,
        )
    if not top:
        # No word of the claim occurs in the opinion at all (no LLM can add anything).
        ctx.decided("deterministic")
        terms = key_term_hits(key_terms(claim.text), opinion_text)
        if not plain:
            return _outcome("prop_not_checked", BACKGROUND, claim, stage="deterministic")
        return _outcome(
            "prop_not_addressed",
            NOT_ADDRESSED,
            claim,
            stage="deterministic",
            label="not_addressed",
            terms=terms,
        )
    ctx.decided("nli" if nli_scores else "deterministic")
    return _outcome("prop_uncertain", UNCERTAIN, claim, stage="nli" if nli_scores else "llm")


def _from_judge(
    r: JudgeResult,
    claim: Claim,
    strong: bool,
    opinion_text: str,
    url: str,
) -> CheckOutcome:
    if r.label == "not_addressed":
        if claim.signal == "weak":
            return _outcome(
                "prop_not_checked",
                BACKGROUND,
                claim,
                stage="llm",
                rationale=r.rationale,
                label="not_addressed",
            )
        terms = key_term_hits(key_terms(claim.text), opinion_text)
        confirmed = (
            strong
            and not_addressed_problem_enabled()
            and len(terms) >= MIN_KEY_TERMS
            and all(t.hits == 0 for t in terms)
        )
        # The evidence for "not addressed" is the absence of the key terms, verified again by
        # evidence.py on the opinion text. If that check finds a term, it stays a warning.
        ev = verify_absent([t.term for t in terms], opinion_text, url) if confirmed else None
        confirmed = confirmed and ev is not None and ev.verified
        return _outcome(
            "prop_not_addressed_confirmed" if confirmed else "prop_not_addressed",
            NOT_ADDRESSED_CONFIRMED if confirmed else NOT_ADDRESSED,
            claim,
            stage="llm",
            evidence=ev if confirmed else None,
            rationale=r.rationale,
            label="not_addressed",
            terms=terms,
        )
    assert r.passage is not None  # check_answer guarantees a passage for these labels
    ev = _verified(r.evidence_quote, opinion_text, url)
    if not ev.verified:
        return _outcome("prop_unverified", UNVERIFIED, claim, stage="llm")
    if r.label == "supports":
        return _outcome(
            "prop_supported",
            SUPPORTED,
            claim,
            stage="llm",
            evidence=ev,
            passage=r.passage,
            rationale=r.rationale,
            label="supports",
        )
    return _outcome(
        "prop_contradicted" if strong else "prop_contradicted_weak",
        CONTRADICTED if strong else CONTRADICTED_WEAK,
        claim,
        stage="llm",
        evidence=ev,
        passage=r.passage,
        rationale=r.rationale,
        label="contradicts",
    )
