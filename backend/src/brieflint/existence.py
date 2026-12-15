"""C1 existence (SPEC §5) plus the local reporter checks of DECISIONS D7."""

from __future__ import annotations

from brieflint.courtlistener import LookupResult
from brieflint.evidence import make_evidence, record_text
from brieflint.extract import EditionRange, ExtractedCitation
from brieflint.models import Finding
from brieflint.outcome import CheckOutcome, Signal
from brieflint.ratelimit import BUDGET_MESSAGE

CL_SITE = "https://www.courtlistener.com"
GRACE_YEARS = 1  # D7: late-decided / late-published cases
# D7 amendment (Review): the date-range check is OFF by default. On LePhantomCite aux_train it
# caught 0 of 126 fake cites and flagged 5-15 of 2,399 clean cites, mostly because reporters-db
# dates are wrong for some series (e.g. F. Supp. "ended 1988", F.R.D. "began 2001").
DATE_CHECK_ENABLED = False
# D7: U.S. Reports volumes 1-90 reprint the nominative reporters (Dall., Cranch, Wheat., ...
# 1790-1874), but reporters-db dates "U.S." from 1875. Skip the date check for them.
US_NOMINATIVE_MAX_VOLUME = 90

VENDOR_UNINDEXED_MESSAGE = (
    "CourtListener doesn't index Westlaw/Lexis numbers. Check this citation in Westlaw or Lexis."
)
NOT_FOUND_UNCOVERED_MESSAGE = (
    "Not found on CourtListener, which doesn't fully cover this reporter. "
    "Check this citation in another database."
)
# D10-P2: reporters where a CourtListener 404 counts as "no such case". Source: Free Law Project,
# "Scanned case law now on CourtListener" (2026-12-14): "Every opinion published in West's major
# federal reporters and its regional reporters", plus all Caselaw Access Project data to 2018.
# Regional reporters are left out: CourtListener notes "Page numbers from parallel reporters are
# not included", and 78 N.W. 853 (Iowa 1899) came back 404. S. Ct., L. Ed. and F. App'x are left
# out until a source says they count as "major".
WELL_COVERED_REPORTERS = frozenset(
    {"U.S.", "F.", "F.2d", "F.3d", "F.4th", "F. Supp.", "F. Supp. 2d", "F. Supp. 3d"}
)


def is_vendor_cite(c: ExtractedCitation) -> bool:
    reporter = c.reporter or ""
    return reporter == "WL" or "LEXIS" in reporter


def _outcome(signal: Signal, status: str, summary: str, **kw: object) -> CheckOutcome:
    return CheckOutcome(signal, Finding(check="existence", status=status, summary=summary, **kw))


def cluster_url(cluster: dict) -> str:
    path = cluster.get("absolute_url") or ""
    return f"{CL_SITE}{path}" if path.startswith("/") else path


def local_check(c: ExtractedCitation, *, date_check: bool | None = None) -> CheckOutcome | None:
    """D7: series that doesn't exist, or a year outside the series' dates (1-year grace)."""
    if c.unknown_series:
        return _outcome("no_such_reporter", "fail", f"No such reporter: {c.reporter}.")
    if not (DATE_CHECK_ENABLED if date_check is None else date_check):
        return None
    if c.year is None or not c.editions:
        return None
    volume = int(c.volume) if (c.volume or "").isdigit() else None
    if c.reporter == "U.S." and volume is not None and volume <= US_NOMINATIVE_MAX_VOLUME:
        return None
    ranges = []
    for ed in c.editions:
        lo = ed.start.year - GRACE_YEARS if ed.start else None
        hi = ed.end.year + GRACE_YEARS if ed.end else None
        if (lo is None or c.year >= lo) and (hi is None or c.year <= hi):
            return None
        ranges.append(ed)
    # Outside every candidate edition: report against the nearest one.
    year = c.year

    def distance(ed: EditionRange) -> int:
        if ed.start and year < ed.start.year:
            return ed.start.year - year
        return year - ed.end.year if ed.end else 0

    ed = min(ranges, key=distance)
    if ed.start and c.year < ed.start.year:
        msg = (
            f"This reporter series began in {ed.start.year}, so a {c.year} case can't appear in it."
        )
    else:
        assert ed.end is not None
        msg = f"This reporter series ended in {ed.end.year}, so a {c.year} case can't appear in it."
    return _outcome("reporter_out_of_range", "fail", msg)


def not_configured() -> CheckOutcome:
    return _outcome(
        "not_configured", "unknown", "Case lookup isn't set up (no CourtListener token)."
    )


def unresolved_short() -> CheckOutcome:
    return _outcome(
        "unresolved_short",
        "unknown",
        "Couldn't tell which earlier citation this short form refers to.",
    )


def from_lookup(c: ExtractedCitation, r: LookupResult) -> CheckOutcome:
    key = c.lookup_key or c.matched_text
    if r.outcome == "budget":
        return _outcome("budget_exhausted", "unknown", BUDGET_MESSAGE)
    if r.outcome == "error":
        return _outcome("lookup_error", "unknown", "Couldn't reach CourtListener. Try again later.")
    if r.outcome == "unparsed":
        return _outcome(
            "unknown_reporter",
            "unknown",
            "CourtListener couldn't read this citation, so it couldn't be checked.",
        )
    if r.status == 200 and r.clusters:
        cluster = r.clusters[0]
        name = cluster.get("case_name") or ""
        evidence = make_evidence(name, record_text(cluster), cluster_url(cluster))
        return _outcome(
            "found",
            "pass" if evidence.verified else "unknown",
            f"Found on CourtListener: {name}." if name else "Found on CourtListener.",
            evidence=evidence,
        )
    if r.status == 404:
        if is_vendor_cite(c):
            return _outcome("vendor_unindexed", "unknown", VENDOR_UNINDEXED_MESSAGE)
        if (c.reporter or "") not in WELL_COVERED_REPORTERS:
            return _outcome("not_found_uncovered", "unknown", NOT_FOUND_UNCOVERED_MESSAGE)
        return _outcome("not_found", "fail", f"No case found at {key}.")
    if r.status == 300:
        return _outcome(
            "ambiguous",
            "unknown",
            f"{key} matches more than one case. Check that it points to the case you mean.",
        )
    if r.status == 400:
        return _outcome(
            "unknown_reporter",
            "unknown",
            "CourtListener doesn't cover this reporter, so this citation couldn't be checked.",
        )
    return _outcome(
        "lookup_error", "unknown", "CourtListener gave an unexpected answer for this citation."
    )


def found_among(cluster: dict, n_candidates: int) -> CheckOutcome:
    """D9: an ambiguous cite resolved to the one candidate whose name matches the brief."""
    name = cluster.get("case_name") or ""
    evidence = make_evidence(name, record_text(cluster), cluster_url(cluster))
    return _outcome(
        "found",
        "pass" if evidence.verified else "unknown",
        f"Found on CourtListener: {name} (matched by case name; {n_candidates} cases share "
        "this citation).",
        evidence=evidence,
    )
