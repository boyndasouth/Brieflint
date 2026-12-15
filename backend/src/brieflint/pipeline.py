"""Check pipeline (M1): extract -> D7 local checks -> cache -> Citation Lookup -> C1/C2 -> verdict.

Shared by the CLI now and the API later. Logs counts only, never document text.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from brieflint import existence, metadata
from brieflint.cache import Cache
from brieflint.courtlistener import CourtListener, LookupResult
from brieflint.extract import ExtractedCitation, extract
from brieflint.models import CitationResult, Paragraph, ResolvedCase
from brieflint.outcome import CheckOutcome
from brieflint.verdict import decide

log = logging.getLogger(__name__)


@dataclass
class CheckRun:
    results: list[CitationResult]
    lookups_requested: int  # unique cites sent to CourtListener (cache misses)
    cache_hits: int
    budget_degraded: bool
    signals: dict[str, list[str]]  # citation id -> internal signals (eval/diagnostics only)
    extracted: list[ExtractedCitation]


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


def _finish(
    cites: list[ExtractedCitation],
    outcomes: dict[str, list[CheckOutcome]],
    need_lookup: list[ExtractedCitation],
    lookups: dict[str, LookupResult],
) -> CheckRun:
    clusters: dict[str, dict] = {}
    for c in need_lookup:
        r = lookups.get(c.lookup_key or "")
        if r is None:
            outcomes[c.id] = [existence.not_configured()]
            continue
        outcomes[c.id], cluster = _apply_lookup(c, r)
        if cluster is not None:
            clusters[c.id] = cluster

    results: list[CitationResult] = []
    for c in cites:
        resolves_to = c.resolves_to
        if c.kind in ("short", "id", "supra"):
            own = outcomes.get(resolves_to or "")
            outcomes[c.id] = list(own) if own else [existence.unresolved_short()]
            cluster = clusters.get(resolves_to or "")
        else:
            cluster = clusters.get(c.id)
        own_outcomes = outcomes.get(c.id, [])
        results.append(
            CitationResult(
                id=c.id,
                paragraph_id=c.paragraph_id,
                matched_text=c.matched_text,
                full_text=c.full_text,
                kind=c.kind,
                resolves_to=resolves_to,
                resolved=_resolved(cluster) if cluster else None,
                verdict=decide(c.kind, own_outcomes),
                findings=[o.finding for o in own_outcomes],
            )
        )

    keys = {c.lookup_key for c in need_lookup if c.lookup_key}
    hits = sum(1 for k in keys if k in lookups and lookups[k].from_cache)
    degraded = any(o.signal == "budget_exhausted" for os_ in outcomes.values() for o in os_)
    signals = {c.id: [o.signal for o in outcomes.get(c.id, [])] for c in cites}
    return CheckRun(results, len(keys) - hits, hits, degraded, signals, cites)


async def run_checks(
    documents: list[list[Paragraph]], *, cl: CourtListener | None, cache: Cache
) -> list[CheckRun]:
    """Check several documents with ONE batched lookup of their unique cache misses."""
    extracted = [extract(paragraphs) for paragraphs in documents]
    prepared = [_prepare(cites) for cites in extracted]
    keys = [c.lookup_key or "" for _, need in prepared for c in need]
    lookups, cache_hits = await _lookups(keys, cl, cache)
    runs = [
        _finish(cites, outcomes, need, lookups)
        for cites, (outcomes, need) in zip(extracted, prepared, strict=True)
    ]
    log.info(
        "check: %d documents, %d citations, %d unique lookups, %d cache hits",
        len(documents),
        sum(len(r.results) for r in runs),
        len(set(keys)) - cache_hits,
        cache_hits,
    )
    return runs


async def run_check(
    paragraphs: list[Paragraph], *, cl: CourtListener | None, cache: Cache
) -> CheckRun:
    (run,) = await run_checks([paragraphs], cl=cl, cache=cache)
    return run
