"""The only place that turns findings into a verdict (SPEC §5, DECISIONS D7)."""

from __future__ import annotations

from collections.abc import Iterable

from brieflint.models import CheckSummary, CitationKind, CitationResult, Verdict
from brieflint.outcome import CheckOutcome, Signal

PROBLEM: frozenset[Signal] = frozenset(
    {"not_found", "no_such_reporter", "reporter_out_of_range", "name_mismatch"}
)
UNVERIFIABLE: frozenset[Signal] = frozenset(
    {
        "unknown_reporter",
        "vendor_unindexed",
        "budget_exhausted",
        "lookup_error",
        "not_configured",
        "unresolved_short",
    }
)
WARNING: frozenset[Signal] = frozenset(
    {"ambiguous", "not_found_uncovered", "name_partial", "year_mismatch", "court_mismatch"}
)


def decide(kind: CitationKind, outcomes: Iterable[CheckOutcome]) -> Verdict:
    if kind in ("statute", "other"):
        return "not_checked"
    outcomes = list(outcomes)
    signals = {o.signal for o in outcomes}
    if signals & PROBLEM:
        return "problem"
    if signals & UNVERIFIABLE:
        return "unverifiable"
    if signals & WARNING:
        return "warning"
    found = [o for o in outcomes if o.signal == "found"]
    # Evidence-or-nothing: "verified" needs the existence evidence to have been string-verified.
    if found and all(o.finding.evidence and o.finding.evidence.verified for o in found):
        return "verified"
    return "unverifiable"


def summarize(results: list[CitationResult], *, footnotes_checked: bool = False) -> CheckSummary:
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
    )
