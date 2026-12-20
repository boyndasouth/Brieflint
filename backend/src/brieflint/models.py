"""API contract (SPEC §6). Shared by the API and the CLI.

Mirror of addin/src/api/types.ts: change both together.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# --- Enumerations -------------------------------------------------------------

Location = Literal["body", "footnote"]
Depth = Literal["fast", "full"]
CitationKind = Literal["full", "short", "id", "supra", "statute", "other"]
Verdict = Literal["verified", "warning", "problem", "unverifiable", "not_checked"]
CheckName = Literal["existence", "metadata", "quote", "proposition", "pinpoint"]
FindingStatus = Literal["pass", "fail", "unknown"]
Stage = Literal["deterministic", "nli", "llm"]
# DECISIONS D16: word-level diff between the brief's quote and the opinion. "gap" marks an
# ellipsis or bracketed insertion in the brief, where the opinion text in between is skipped.
DiffOp = Literal["equal", "insert", "delete", "replace", "gap"]
# DECISIONS D25: what the C4 check concluded ("" when it couldn't decide).
PropositionLabel = Literal["supports", "contradicts", "not_addressed", ""]

MAX_REQUEST_CHARS = 200_000


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- POST /checks ---------------------------------------------------------------


class Paragraph(_Model):
    id: str
    text: str
    location: Location = "body"


class CheckOptions(_Model):
    depth: Depth = "full"
    privacy_mode: bool = False


class CheckRequest(_Model):
    paragraphs: list[Paragraph]
    options: CheckOptions = Field(default_factory=CheckOptions)


class CheckAccepted(_Model):
    check_id: str
    citation_count: int


# --- Citation result object -------------------------------------------------------


class Evidence(_Model):
    snippet: str = ""
    source_url: str = ""
    # Only evidence.py may set this to True, after string-verifying the snippet.
    verified: bool = False


class DiffPart(_Model):
    """One run of words: `brief` is the brief's text, `opinion` the opinion's (D16).
    equal: same words; replace: changed; delete: only in the brief; insert: only in the opinion."""

    op: DiffOp
    brief: str = ""
    opinion: str = ""


class QuoteDetail(_Model):
    """C3 details (DECISIONS D16). `brief_text` is document text: returned, never logged/stored."""

    brief_text: str
    opinion_text: str = ""  # the matched opinion text (same as the verified evidence snippet)
    opinion_type: str = ""  # "lead", "combined", "dissent", "concurrence", ...
    opinion_author: str = ""
    notes: list[str] = Field(default_factory=list)  # differences that still pass (D14 item 3)
    diff: list[DiffPart] = Field(default_factory=list)


class KeyTermHits(_Model):
    """D22 item 2: a key term of the claim and how often it occurs in the whole opinion."""

    term: str
    hits: int


class PropositionDetail(_Model):
    """C4 details (DECISIONS D25). `claim` is document text: returned, never logged/stored.
    `passage_text` is filled only from verified evidence (the API strips anything else)."""

    claim: str
    passage_text: str = ""
    rationale: str = ""
    label: PropositionLabel = ""
    opinion_type: str = ""
    opinion_author: str = ""
    key_terms: list[KeyTermHits] = Field(default_factory=list)


class Finding(_Model):
    check: CheckName
    status: FindingStatus
    summary: str
    evidence: Evidence | None = None
    stage: Stage = "deterministic"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    quote: QuoteDetail | None = None  # C3 only (D16)
    proposition: PropositionDetail | None = None  # C4 only (D25)


class ResolvedCase(_Model):
    cluster_id: int
    case_name: str = ""
    court: str = ""
    date_filed: str = ""
    url: str = ""


class CitationResult(_Model):
    id: str
    paragraph_id: str
    matched_text: str
    full_text: str
    kind: CitationKind
    resolves_to: str | None = None
    resolved: ResolvedCase | None = None
    verdict: Verdict
    findings: list[Finding] = Field(default_factory=list)
    # D35: checks that couldn't run on a cite whose verdict another finding set.
    notes: list[str] = Field(default_factory=list)


# --- SSE event payloads (GET /checks/{id}/events) ---------------------------------


# D38: what the server is doing, so the pane can say "Waiting for another check to finish…".
ProgressStage = Literal["queued", "looking_up", "quotes", "propositions"]


class ProgressEvent(_Model):
    """`done` of `total` citations have their final result."""

    done: int
    total: int
    stage: ProgressStage | None = None


class BudgetEvent(_Model):
    """D39: something this check needed was rationed. No provider counters or reserve size."""

    degraded: bool
    checking_available: bool = True  # the public CourtListener allowance for today isn't used up
    ai_review_available: bool = True  # the judge (Groq) can still be asked today


class CheckSummary(_Model):
    """Payload of the `done` event."""

    citations: int
    verified: int = 0
    problems: int = 0
    warnings: int = 0
    unverifiable: int = 0
    not_checked: int = 0
    footnotes_checked: bool = False
    # D13: quotes not checked because the per-check opinion-fetch cap or the budget ran out.
    quotes_over_limit: int = 0
    # D19: propositions not checked because the per-check opinion-fetch cap or the budget ran out.
    propositions_over_limit: int = 0


class ErrorEvent(_Model):
    message: str


# --- GET /health, GET /budget ------------------------------------------------------


class Health(_Model):
    status: Literal["ok"] = "ok"
    version: str


class Budget(_Model):
    """GET /v1/budget (D39): only what a visitor needs to know."""

    degraded: bool
    checking_available: bool  # a check can start today (public CourtListener allowance left)
    ai_review_available: bool  # AI review (C4 judge) can still run today
    checks_left_this_hour: int  # for the caller's own client bucket
    checks_without_client_ip_today: int  # accepted checks in the shared "unknown" bucket
