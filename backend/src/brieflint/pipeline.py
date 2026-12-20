"""Check pipeline: extract -> D7 local checks -> cache -> Citation Lookup -> C1/C2 -> C3 -> C4 ->
verdict.

C3 (M3, DECISIONS D13-D15): quotes are attached to citations; the cases they point to (short
cites, Id. and supra through the full cite they resolve to) are fetched once each, in document
order, within the per-check cap and the CourtListener budget, and each quote is checked.

C4 (M4, DECISIONS D19-D25): each case cite's claim (claims.py) is checked against the opinion
of the case it cites (proposition.py). Opinions fetched for C3 are reused; other cases are fetched
in D19 priority order within what is left of the same per-check cap. A cite whose resolved case is
a different case (name_mismatch) gets no C4. If neither the NLI model nor an LLM is available
(or privacy mode is on without NLI), C4 doesn't run and `propositions_unavailable` says so.

Streaming (M6, DECISIONS D38): an optional `PipelineEvents` sink gets a progress event at each
stage and each citation's final result as soon as nothing is left to run for it. Without a sink,
behaviour is unchanged; with one, results are the same objects `CheckRun.results` holds.

Shared by the CLI and the API. Logs counts only, never document text.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal, Protocol

from brieflint import existence, metadata, proposition, quotes
from brieflint.cache import Cache
from brieflint.claims import Claim, extract_claims
from brieflint.courtlistener import CourtListener, LookupResult
from brieflint.extract import Document, ExtractedCitation, extract_document
from brieflint.llm import Complete, providers
from brieflint.models import CitationResult, Depth, Paragraph, ProgressStage, ResolvedCase
from brieflint.nli import NLI
from brieflint.opinion_text import OpinionLoad, load_opinions, max_fetches_from_env
from brieflint.outcome import CheckOutcome, Signal
from brieflint.quote_spans import Quote, attach_quotes
from brieflint.verdict import decide, notes

log = logging.getLogger(__name__)

_LOAD_SIGNAL: dict[str, Signal] = {
    "no_text": "quote_no_text",
    "budget": "quote_over_limit",
    "cap": "quote_over_limit",
    "error": "quote_fetch_error",
    "not_configured": "quote_not_configured",
}
_PROP_LOAD_SIGNAL: dict[str, Signal] = {
    "no_text": "prop_no_text",
    "budget": "prop_over_limit",
    "cap": "prop_over_limit",
    "error": "prop_fetch_error",
    "not_configured": "prop_not_configured",
}

# "existence" is internal (eval scripts that measure C1/C2 only, D19 item 1).
RunDepth = Depth | Literal["existence"]


class PipelineEvents(Protocol):
    """Receives streaming events (D38). Called synchronously from the pipeline."""

    def progress(self, stage: ProgressStage, done: int, total: int) -> None: ...

    def citation(self, result: CitationResult) -> None: ...


@dataclass
class CheckRun:
    results: list[CitationResult]
    lookups_requested: int  # unique cites sent to CourtListener (cache misses)
    cache_hits: int
    budget_degraded: bool
    signals: dict[str, list[str]]  # citation id -> internal signals (eval/diagnostics only)
    extracted: list[ExtractedCitation]
    # C3 (M3)
    quotes_checked: int = 0  # quotes with an owner that C3 looked at
    quotes_over_limit: int = 0  # quotes not checked: per-check cap or budget reached (D13)
    opinion_requests: int = 0  # GET /opinions/ calls made for this document
    opinion_cache_hits: int = 0
    # C4 (M4)
    propositions_checked: int = 0
    propositions_over_limit: int = 0  # D19: cap or budget reached
    propositions_unavailable: bool = False  # no NLI and no LLM (or privacy mode without NLI)
    stages: dict[str, int] = field(default_factory=dict)  # stage that decided C4 -> count
    nli_calls: int = 0
    llm_calls: dict[str, int] = field(default_factory=dict)
    llm_failures: dict[str, int] = field(default_factory=dict)
    llm_downgrades: dict[str, int] = field(default_factory=dict)
    llm_tokens_in: int = 0
    llm_tokens_out: int = 0


@dataclass
class _Resolved:
    """C1/C2 outcomes and the matched cluster for each citation of one document."""

    doc: Document
    outcomes: dict[str, list[CheckOutcome]]
    clusters: dict[str, dict]
    lookup_keys: set[str]
    quote_outcomes: dict[str, list[CheckOutcome]] = field(default_factory=dict)
    prop_outcomes: dict[str, list[CheckOutcome]] = field(default_factory=dict)

    def own(self, cid: str) -> list[CheckOutcome]:
        return [
            *self.outcomes.get(cid, []),
            *self.quote_outcomes.get(cid, []),
            *self.prop_outcomes.get(cid, []),
        ]


@dataclass
class _Emitter:
    """Sends each citation once, when its findings are complete (D38 item 2)."""

    events: PipelineEvents | None
    res: _Resolved
    stage_name: ProgressStage = "looking_up"
    sent: set[str] = field(default_factory=set)

    def stage(self, name: ProgressStage) -> None:
        self.stage_name = name
        if self.events is not None:
            self.events.progress(name, len(self.sent), len(self.res.doc.citations))

    def final(self, cites: list[ExtractedCitation]) -> None:
        if self.events is None:
            return
        fresh = [c for c in cites if c.id not in self.sent]
        for c in fresh:
            self.sent.add(c.id)
            self.events.citation(_result(self.res, c))
        if fresh:
            self.events.progress(self.stage_name, len(self.sent), len(self.res.doc.citations))


def _resolved(cluster: dict) -> ResolvedCase:
    court = cluster.get("court_id") or cluster.get("court") or ""
    return ResolvedCase(
        cluster_id=int(cluster.get("id") or 0),
        case_name=cluster.get("case_name") or "",
        court=court if isinstance(court, str) else "",
        date_filed=str(cluster.get("date_filed") or ""),
        url=existence.cluster_url(cluster),
    )


async def _lookups(
    keys: list[str], cl: CourtListener | None, cache: Cache
) -> tuple[dict[str, LookupResult], int]:
    unique = list(dict.fromkeys(keys))
    cached = await cache.get_lookups(unique)
    results = {
        k: LookupResult(k, "ok", v.status, v.clusters, v.error_message, from_cache=True)
        for k, v in cached.items()
    }
    misses = [k for k in unique if k not in cached]
    if misses and cl is not None:
        fresh = await cl.lookup_citations(misses)
        for k, r in fresh.items():
            results[k] = r
            if r.outcome == "ok" and r.status in (200, 300, 400, 404):
                await cache.put_lookup(k, r.status, r.clusters, r.error_message)
    return results, len(cached)


def _prepare(cites: list[ExtractedCitation]) -> tuple[dict, list[ExtractedCitation]]:
    """D7 local checks; returns (outcomes so far, full cites that need Citation Lookup)."""
    outcomes: dict[str, list[CheckOutcome]] = {}
    need_lookup: list[ExtractedCitation] = []
    for c in cites:
        if c.kind != "full":
            continue
        local = existence.local_check(c)
        if local is not None:
            outcomes[c.id] = [local]  # D7: never spend CourtListener budget on these
        elif c.lookup_key:
            need_lookup.append(c)
        else:
            outcomes[c.id] = [existence.unresolved_short()]
    return outcomes, need_lookup


def _apply_lookup(c: ExtractedCitation, r: LookupResult) -> tuple[list[CheckOutcome], dict | None]:
    """C1, then C2 against the matching cluster (D9 for ambiguous cites)."""
    o = existence.from_lookup(c, r)
    if o.signal == "found":
        cluster = r.clusters[0]
        return [o, *metadata.check(c, cluster)], cluster
    if o.signal == "ambiguous" and r.clusters:
        cluster, extra = metadata.resolve_ambiguous(c, r.clusters)
        if cluster is not None:
            return [existence.found_among(cluster, len(r.clusters)), *extra], cluster
        return [o, *extra], None
    return [o], None


def _resolve(
    doc: Document,
    outcomes: dict[str, list[CheckOutcome]],
    need_lookup: list[ExtractedCitation],
    lookups: dict[str, LookupResult],
) -> _Resolved:
    """C1/C2 for every citation; short cites, Id. and supra inherit their full cite's."""
    clusters: dict[str, dict] = {}
    for c in need_lookup:
        r = lookups.get(c.lookup_key or "")
        if r is None:
            outcomes[c.id] = [existence.not_configured()]
            continue
        outcomes[c.id], cluster = _apply_lookup(c, r)
        if cluster is not None:
            clusters[c.id] = cluster
    for c in doc.citations:
        if c.kind in ("short", "id", "supra"):
            own = outcomes.get(c.resolves_to or "")
            outcomes[c.id] = list(own) if own else [existence.unresolved_short()]
            if c.resolves_to in clusters:
                clusters[c.id] = clusters[c.resolves_to]
    keys = {c.lookup_key for c in need_lookup if c.lookup_key}
    return _Resolved(doc, outcomes, clusters, keys)


def _quote_targets(res: _Resolved) -> list[tuple[Quote, ExtractedCitation, dict | None]]:
    """Quotes with an owner, in document order, and the case each must be checked against."""
    by_id = {c.id: c for c in res.doc.citations}
    out = []
    for q in attach_quotes(res.doc.text, res.doc.citations):
        owner = by_id.get(q.owner or "")
        if owner is None or owner.kind in ("statute", "other"):
            continue
        out.append((q, owner, res.clusters.get(owner.id)))
    return out


def _judge_title(cite: ExtractedCitation, cites: dict[str, ExtractedCitation]) -> str:
    full = cites.get(cite.resolves_to or "", cite)
    return "Justice" if (full.court == "scotus" or full.reporter == "U.S.") else "Judge"


def _strong(q: Quote, owner: ExtractedCitation, cites: dict[str, ExtractedCitation]) -> bool:
    """D17 item 7: strong ownership from quote_spans, and an Id./short/supra owner whose full
    cite is in the same paragraph."""
    if not q.strong:
        return False
    if owner.kind in ("id", "short", "supra"):
        full = cites.get(owner.resolves_to or "")
        return full is not None and full.paragraph_id == owner.paragraph_id
    return True


async def _check_quotes(
    res: _Resolved, *, cl: CourtListener | None, cache: Cache, max_fetches: int
) -> tuple[int, int, int, int, bool, dict[int, OpinionLoad]]:
    """C3 for one document. Returns (quotes checked, over limit, requests, cache hits, degraded,
    the opinions loaded, for C4 to reuse)."""
    targets = _quote_targets(res)
    # Only cases with a quote to check are fetched, once each, in document order (D13).
    wanted = [
        int(cluster.get("id") or 0)
        for q, _, cluster in sorted(targets, key=lambda t: t[0].start)
        if cluster is not None and not q.ambiguous
    ]
    loads: dict[int, OpinionLoad] = {}
    requests = hits = 0
    if wanted:
        loads, stats = await load_opinions(wanted, cl=cl, cache=cache, max_fetches=max_fetches)
        requests, hits = stats.requests, stats.cache_hits
    by_id = {c.id: c for c in res.doc.citations}
    checked = over = 0
    degraded = False
    for q, owner, cluster in targets:
        if cluster is None:
            continue  # C1 already explains why (not found, unverifiable, ...)
        checked += 1
        if q.ambiguous:
            o = quotes.not_checked("quote_owner_ambiguous", q.text)
        else:
            load = loads[int(cluster.get("id") or 0)]
            if load.status == "ok":
                o = quotes.check_quote(
                    q.text,
                    load.opinions,
                    existence.cluster_url(cluster),
                    judge_title=_judge_title(owner, by_id),
                    strong=_strong(q, owner, by_id),
                )
            else:
                o = quotes.not_checked(_LOAD_SIGNAL[load.status], q.text)
                over += o.signal == "quote_over_limit"
                degraded = degraded or load.status == "budget"
        res.quote_outcomes.setdefault(owner.id, []).append(o)
    return checked, over, requests, hits, degraded, loads


def _fetch_priority(claim: Claim, cluster_id: int, loaded: dict[int, OpinionLoad]) -> int:
    """D19 item 3: already loaded, then explanatory parentheticals, then plain signals, then
    Cf./See generally/Compare."""
    if cluster_id in loaded:
        return 0
    if claim.where == "parenthetical":
        return 1
    return 2 if claim.signal == "plain" else 3


async def _check_propositions(
    res: _Resolved,
    *,
    cl: CourtListener | None,
    cache: Cache,
    max_fetches: int,
    loaded: dict[int, OpinionLoad],
    ctx: proposition.PropositionContext,
    emit: _Emitter | None = None,
) -> tuple[int, int, int, int, bool]:
    """C4 for one document. Returns (checked, over limit, requests, cache hits, degraded)."""
    claims = extract_claims(res.doc.text, res.doc.citations)
    targets: list[tuple[int, Claim, ExtractedCitation, dict]] = []
    for n, c in enumerate(res.doc.citations):
        k = claims.get(c.id)
        cluster = res.clusters.get(c.id)
        if k is None or cluster is None:
            continue  # not a case cite, or C1 already explains why there is no case
        if any(o.signal == "name_mismatch" for o in res.outcomes.get(c.id, [])):
            continue  # D19 item 4: the resolved case is not the case the brief means
        if k.skip:
            o = proposition.skipped(k)
            if o is not None:
                res.prop_outcomes.setdefault(c.id, []).append(o)
            continue
        targets.append((n, k, c, cluster))
    if emit is not None:  # every cite without a claim to check is complete now
        pending = {t[2].id for t in targets}
        emit.final([c for c in res.doc.citations if c.id not in pending])
    order = sorted(
        targets, key=lambda t: (_fetch_priority(t[1], int(t[3].get("id") or 0), loaded), t[0])
    )
    wanted = [int(t[3].get("id") or 0) for t in order if int(t[3].get("id") or 0) not in loaded]
    loads = dict(loaded)
    requests = hits = 0
    if wanted:
        fresh, stats = await load_opinions(wanted, cl=cl, cache=cache, max_fetches=max_fetches)
        loads.update(fresh)
        requests, hits = stats.requests, stats.cache_hits
    checked = over = 0
    degraded = False
    for _, k, c, cluster in targets:
        checked += 1
        load = loads[int(cluster.get("id") or 0)]
        if load.status == "ok":
            citation = cluster.get("case_name") or c.full_text
            o = await proposition.check_claim(
                k, citation, load.opinions, existence.cluster_url(cluster), ctx
            )
        else:
            o = proposition.not_checked(_PROP_LOAD_SIGNAL[load.status], k.text)
            over += o.signal == "prop_over_limit"
            degraded = degraded or load.status == "budget"
        res.prop_outcomes.setdefault(c.id, []).append(o)
        if emit is not None:
            emit.final([c])
    return checked, over, requests, hits, degraded


def _results(res: _Resolved) -> list[CitationResult]:
    return [_result(res, c) for c in res.doc.citations]


def _result(res: _Resolved, c: ExtractedCitation) -> CitationResult:
    cluster = res.clusters.get(c.id)
    own = res.own(c.id)
    verdict = decide(c.kind, own)
    return CitationResult(
        id=c.id,
        paragraph_id=c.paragraph_id,
        matched_text=c.matched_text,
        full_text=c.full_text,
        kind=c.kind,
        resolves_to=c.resolves_to,
        resolved=_resolved(cluster) if cluster else None,
        verdict=verdict,
        findings=[o.finding for o in own],
        notes=notes(verdict, own),
    )


async def run_checks(
    documents: list[list[Paragraph]],
    *,
    cl: CourtListener | None,
    cache: Cache,
    depth: RunDepth = "full",
    max_opinion_fetches: int | None = None,
    privacy_mode: bool = False,
    nli: NLI | None = None,
    llm_complete: Complete | None = None,
    events: PipelineEvents | None = None,
    extracted: list[Document] | None = None,
    llm_gate: proposition.LLMGate | None = None,
) -> list[CheckRun]:
    """Check several documents with ONE batched lookup of their unique cache misses.

    depth (D19): "fast" = C1-C3, "full" = C1-C4, "existence" (eval only) = C1/C2. The
    opinion-fetch cap applies per document and is shared by C3 and C4. `privacy_mode` means no
    LLM call, ever (D25). `nli` is the loaded model (None: no NLI stage); `llm_complete` replaces
    the LiteLLM call (tests replay recorded responses). `events` receives streaming events (D38;
    one document only); `extracted` skips extraction when the caller already did it; `llm_gate`
    is the server's public Groq budget (D39), whose `complete` the caller passes as `llm_complete`.
    """
    c4_available = nli is not None or (not privacy_mode and bool(providers()))
    if events is not None and len(documents) != 1:
        raise ValueError("streaming events need exactly one document")
    docs = extracted if extracted is not None else [extract_document(p) for p in documents]
    if events is not None:
        events.progress("looking_up", 0, len(docs[0].citations))
    prepared = [_prepare(d.citations) for d in docs]
    keys = [c.lookup_key or "" for _, need in prepared for c in need]
    lookups, cache_hits = await _lookups(keys, cl, cache)
    cap = max_fetches_from_env() if max_opinion_fetches is None else max_opinion_fetches
    runs: list[CheckRun] = []
    for doc, (outcomes, need) in zip(docs, prepared, strict=True):
        res = _resolve(doc, outcomes, need, lookups)
        emit = _Emitter(events, res)
        # No case behind it: C3 and C4 skip these, so C1/C2 is the whole answer.
        emit.final([c for c in doc.citations if c.id not in res.clusters])
        checked = over = requests = hits = 0
        quote_degraded = prop_degraded = False
        loaded: dict[int, OpinionLoad] = {}
        if depth in ("fast", "full"):
            emit.stage("quotes")
            checked, over, requests, hits, quote_degraded, loaded = await _check_quotes(
                res, cl=cl, cache=cache, max_fetches=cap
            )
        ctx = proposition.PropositionContext(
            nli, privacy_mode, complete=llm_complete, gate=llm_gate
        )
        p_checked = p_over = 0
        if depth == "full" and c4_available:
            emit.stage("propositions")
            p_checked, p_over, p_req, p_hits, prop_degraded = await _check_propositions(
                res,
                cl=cl,
                cache=cache,
                max_fetches=max(0, cap - requests),
                loaded=loaded,
                ctx=ctx,
                emit=emit,
            )
            requests += p_req
            hits += p_hits
        results = _results(res)
        emit.final(doc.citations)  # whatever is left (fast depth, no C4, or nothing to check)
        lookup_hits = sum(1 for k in res.lookup_keys if k in lookups and lookups[k].from_cache)
        all_outcomes = [o for cid in {c.id for c in doc.citations} for o in res.own(cid)]
        degraded = (
            quote_degraded
            or prop_degraded
            or any(o.signal == "budget_exhausted" for o in all_outcomes)
        )
        signals = {c.id: [o.signal for o in res.own(c.id)] for c in doc.citations}
        js = ctx.judge_stats
        runs.append(
            CheckRun(
                results,
                len(res.lookup_keys) - lookup_hits,
                lookup_hits,
                degraded,
                signals,
                doc.citations,
                quotes_checked=checked,
                quotes_over_limit=over,
                opinion_requests=requests,
                opinion_cache_hits=hits,
                propositions_checked=p_checked,
                propositions_over_limit=p_over,
                propositions_unavailable=depth == "full" and not c4_available,
                stages=dict(ctx.stages),
                nli_calls=ctx.nli_calls,
                llm_calls=dict(js.calls),
                llm_failures=dict(js.failures),
                llm_downgrades=dict(js.downgrades),
                llm_tokens_in=js.tokens_in,
                llm_tokens_out=js.tokens_out,
            )
        )
    log.info(
        "check: %d documents, %d citations, %d unique lookups, %d cache hits, %d quotes, "
        "%d opinion requests, %d quotes over limit, %d propositions, %d over limit, "
        "stages %s, %d LLM calls, %d LLM downgrades",
        len(documents),
        sum(len(r.results) for r in runs),
        len(set(keys)) - cache_hits,
        cache_hits,
        sum(r.quotes_checked for r in runs),
        sum(r.opinion_requests for r in runs),
        sum(r.quotes_over_limit for r in runs),
        sum(r.propositions_checked for r in runs),
        sum(r.propositions_over_limit for r in runs),
        {k: sum(r.stages.get(k, 0) for r in runs) for k in ("deterministic", "nli", "llm")},
        sum(sum(r.llm_calls.values()) for r in runs),
        sum(sum(r.llm_downgrades.values()) for r in runs),
    )
    return runs


async def run_check(
    paragraphs: list[Paragraph],
    *,
    cl: CourtListener | None,
    cache: Cache,
    depth: RunDepth = "full",
    max_opinion_fetches: int | None = None,
    privacy_mode: bool = False,
    nli: NLI | None = None,
    llm_complete: Complete | None = None,
    events: PipelineEvents | None = None,
    extracted: Document | None = None,
    llm_gate: proposition.LLMGate | None = None,
) -> CheckRun:
    (run,) = await run_checks(
        [paragraphs],
        cl=cl,
        cache=cache,
        depth=depth,
        max_opinion_fetches=max_opinion_fetches,
        privacy_mode=privacy_mode,
        nli=nli,
        llm_complete=llm_complete,
        events=events,
        extracted=None if extracted is None else [extracted],
        llm_gate=llm_gate,
    )
    return run
