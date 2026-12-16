"""The only place that turns findings into a verdict (SPEC §5, DECISIONS D7)."""

from __future__ import annotations

from collections.abc import Iterable

from brieflint.models import CheckSummary, CitationKind, CitationResult, Verdict
from brieflint.outcome import CheckOutcome, Signal

PROBLEM: frozenset[Signal] = frozenset(
    {
        "not_found",
        "no_such_reporter",
        "reporter_out_of_range",
        "name_mismatch",
        "quote_not_found",
        "prop_contradicted",
        "prop_not_addressed_confirmed",
    }
)
UNVERIFIABLE: frozenset[Signal] = frozenset(
    {
        "unknown_reporter",
        "vendor_unindexed",
        "budget_exhausted",
        "lookup_error",
        "not_configured",
        "unresolved_short",
        "quote_unverified",
        "quote_no_text",
        "quote_over_limit",
        "quote_fetch_error",
        "quote_not_configured",
        # C4 (D22 item 4): "verified" needs every check that ran to pass with verified evidence.
        "prop_uncertain",
        "prop_unverified",
        "prop_no_text",
        "prop_over_limit",
        "prop_fetch_error",
        "prop_not_configured",
    }
)
WARNING: frozenset[Signal] = frozenset(
    {
        "ambiguous",
        "not_found_uncovered",
        "name_partial",
        "year_mismatch",
        "court_mismatch",
        "quote_near_miss",
        "quote_not_found_weak",
        "quote_minority_opinion",
        "prop_contradicted_weak",
        "prop_not_addressed",
    }
)
# C3 findings that never change the verdict: a short quote that didn't match exactly, or a quote
# whose owner is unclear (D14 item 6, D15 item 5). C3 counts as not having run.
NEUTRAL: frozenset[Signal] = frozenset(
    {"quote_too_short", "quote_owner_ambiguous", "prop_supported", "prop_not_checked"}
)


def decide(kind: CitationKind, outcomes: Iterable[CheckOutcome]) -> Verdict:
    if kind in ("statute", "other"):
        return "not_checked"
    outcomes = list(outcomes)
    signals = {o.signal for o in outcomes}
    if signals & PROBLEM:
        return "problem"
    # D35: a real finding is never hidden by a check that couldn't run. Unverifiable only when
    # no check produced a finding; the checks that couldn't run become notes (see notes()).
    if signals & WARNING:
        return "warning"
    if signals & UNVERIFIABLE:
        return "unverifiable"
    found = [o for o in outcomes if o.signal == "found"]
    # Evidence-or-nothing: "verified" needs the existence evidence to have been string-verified.
    if found and all(o.finding.evidence and o.finding.evidence.verified for o in found):
        return "verified"
    return "unverifiable"


_NOTE_PREFIX = {
    "existence": "Citation couldn't be looked up",
    "quote": "A quote couldn't be checked",
    "proposition": "Proposition couldn't be checked",
}


def notes(verdict: Verdict, outcomes: Iterable[CheckOutcome]) -> list[str]:
    """D35: on a problem or warning, the checks that couldn't run, in plain words."""
    if verdict not in ("problem", "warning"):
        return []
    out: list[str] = []
    for o in outcomes:
        if o.signal in UNVERIFIABLE:
            prefix = _NOTE_PREFIX.get(o.finding.check, "A check couldn't run")
            note = f"{prefix}: {o.finding.summary}"
            if note not in out:
                out.append(note)
    return out


def summarize(
    results: list[CitationResult],
    *,
    footnotes_checked: bool = False,
    quotes_over_limit: int = 0,
    propositions_over_limit: int = 0,
) -> CheckSummary:
    counts = {v: 0 for v in ("verified", "problem", "warning", "unverifiable", "not_checked")}
    for r in results:
        counts[r.verdict] += 1
    return CheckSummary(
        citations=len(results),
        verified=counts["verified"],
        problems=counts["problem"],
        warnings=counts["warning"],
        unverifiable=counts["unverifiable"],
        not_checked=counts["not_checked"],
        footnotes_checked=footnotes_checked,
        quotes_over_limit=quotes_over_limit,
        propositions_over_limit=propositions_over_limit,
    )
