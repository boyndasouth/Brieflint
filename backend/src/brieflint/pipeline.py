"""Check pipeline: extract -> D7 local checks -> cache -> Citation Lookup -> C1/C2 -> C3 -> verdict.

C3 (M3, DECISIONS D13-D15): quotes are attached to citations; the cases they point to (short
cites, Id. and supra through the full cite they resolve to) are fetched once each, in document
order, within the per-check cap and the CourtListener budget, and each quote is checked.

Shared by the CLI and the API. Logs counts only, never document text.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from brieflint import existence, metadata, quotes
from brieflint.cache import Cache
from brieflint.courtlistener import CourtListener, LookupResult
from brieflint.extract import Document, ExtractedCitation, extract_document
from brieflint.models import CitationResult, Depth, Paragraph, ResolvedCase
from brieflint.opinion_text import OpinionLoad, load_opinions, max_fetches_from_env
from brieflint.outcome import CheckOutcome, Signal
from brieflint.quote_spans import Quote, attach_quotes
from brieflint.verdict import decide

log = logging.getLogger(__name__)

_LOAD_SIGNAL: dict[str, Signal] = {
    "no_text": "quote_no_text",
    "budget": "quote_over_limit",
    "cap": "quote_over_limit",
    "error": "quote_fetch_error",
    "not_configured": "quote_not_configured",
}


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


@dataclass
class _Resolved:
    """C1/C2 outcomes and the matched cluster for each citation of one document."""

    doc: Document
    outcomes: dict[str, list[CheckOutcome]]
    clusters: dict[str, dict]
    lookup_keys: set[str]
    quote_outcomes: dict[str, list[CheckOutcome]] = field(default_factory=dict)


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
) -> tuple[int, int, int, int, bool]:
    """C3 for one document. Returns (quotes checked, over limit, requests, cache hits, degraded)."""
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
    return checked, over, requests, hits, degraded


def _results(res: _Resolved) -> list[CitationResult]:
    results: list[CitationResult] = []
    for c in res.doc.citations:
        cluster = res.clusters.get(c.id)
        own = [*res.outcomes.get(c.id, []), *res.quote_outcomes.get(c.id, [])]
        results.append(
            CitationResult(
                id=c.id,
                paragraph_id=c.paragraph_id,
                matched_text=c.matched_text,
                full_text=c.full_text,
                kind=c.kind,
                resolves_to=c.resolves_to,
                resolved=_resolved(cluster) if cluster else None,
                verdict=decide(c.kind, own),
                findings=[o.finding for o in own],
            )
        )
    return results


async def run_checks(
    documents: list[list[Paragraph]],
    *,
    cl: CourtListener | None,
    cache: Cache,
    depth: Depth = "full",
    max_opinion_fetches: int | None = None,
) -> list[CheckRun]:
    """Check several documents with ONE batched lookup of their unique cache misses.

    depth="fast" runs C1/C2 only (SPEC §6). The opinion-fetch cap applies per document.
    """
    docs = [extract_document(paragraphs) for paragraphs in documents]
    prepared = [_prepare(d.citations) for d in docs]
    keys = [c.lookup_key or "" for _, need in prepared for c in need]
    lookups, cache_hits = await _lookups(keys, cl, cache)
    cap = max_fetches_from_env() if max_opinion_fetches is None else max_opinion_fetches
    runs: list[CheckRun] = []
    for doc, (outcomes, need) in zip(docs, prepared, strict=True):
        res = _resolve(doc, outcomes, need, lookups)
        checked = over = requests = hits = 0
        quote_degraded = False
        if depth == "full":
            checked, over, requests, hits, quote_degraded = await _check_quotes(
                res, cl=cl, cache=cache, max_fetches=cap
            )
        results = _results(res)
        lookup_hits = sum(1 for k in res.lookup_keys if k in lookups and lookups[k].from_cache)
        all_outcomes = [
            o
            for cid in {c.id for c in doc.citations}
            for o in (*res.outcomes.get(cid, []), *res.quote_outcomes.get(cid, []))
        ]
        degraded = quote_degraded or any(o.signal == "budget_exhausted" for o in all_outcomes)
        signals = {
            c.id: [
                o.signal for o in (*res.outcomes.get(c.id, []), *res.quote_outcomes.get(c.id, []))
            ]
            for c in doc.citations
        }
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
            )
        )
    log.info(
        "check: %d documents, %d citations, %d unique lookups, %d cache hits, %d quotes, "
        "%d opinion requests, %d quotes over limit",
        len(documents),
        sum(len(r.results) for r in runs),
        len(set(keys)) - cache_hits,
        cache_hits,
        sum(r.quotes_checked for r in runs),
        sum(r.opinion_requests for r in runs),
        sum(r.quotes_over_limit for r in runs),
    )
    return runs


async def run_check(
    paragraphs: list[Paragraph],
    *,
    cl: CourtListener | None,
    cache: Cache,
    depth: Depth = "full",
    max_opinion_fetches: int | None = None,
) -> CheckRun:
    (run,) = await run_checks(
        [paragraphs], cl=cl, cache=cache, depth=depth, max_opinion_fetches=max_opinion_fetches
    )
    return run
