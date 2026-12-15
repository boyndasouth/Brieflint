"""Internal result type shared by the check modules and verdict.py (not part of the API contract).

Each check returns `CheckOutcome`s: a user-facing `Finding` (SPEC §6) plus a machine `Signal`.
verdict.py is the only place that turns signals into a verdict (SPEC §5).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from brieflint.models import Finding

Signal = Literal[
    # C1 existence
    "found",  # CourtListener resolved the cite to exactly one case
    "not_found",  # valid cite, no case at that location (404), in a well-covered reporter
    "not_found_uncovered",  # D10-P2: 404 in a reporter CourtListener covers only partly
    "vendor_unindexed",  # D10-P1: 404 on a Westlaw/Lexis number (CourtListener doesn't index them)
    "ambiguous",  # cite matched more than one case (300)
    "unknown_reporter",  # CourtListener doesn't cover this (real) reporter (400)
    "no_such_reporter",  # D7: reporter series doesn't exist at all
    "reporter_out_of_range",  # D7: case year outside the reporter series' dates
    "budget_exhausted",  # CourtListener allowance used up
    "lookup_error",  # CourtListener unreachable / unexpected error
    "not_configured",  # no CourtListener token
    "unresolved_short",  # short cite / Id. / supra we couldn't tie to a full cite
    # C2 metadata
    "name_ok",
    "name_mismatch",  # similarity < 0.5: likely a different case at a real cite
    "name_partial",  # similarity 0.5-0.8
    "name_unknown",  # brief or record has no comparable name
    "year_ok",
    "year_mismatch",
    "court_ok",
    "court_mismatch",
]


@dataclass(frozen=True)
class CheckOutcome:
    signal: Signal
    finding: Finding
