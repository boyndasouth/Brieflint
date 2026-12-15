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


async def run_check(
    paragraphs: list[Paragraph], *, cl: CourtListener | None, cache: Cache
) -> CheckRun:
    cites = extract(paragraphs)
    outcomes: dict[str, list[CheckOutcome]] = {}
    clusters: dict[str, dict] = {}

    full = [c for c in cites if c.kind == "full"]
    need_lookup: list[ExtractedCitation] = []
    for c in full:
        local = existence.local_check(c)
        if local is not None:
            outcomes[c.id] = [local]  # D7: never spend CourtListener budget on these
        elif c.lookup_key:
            need_lookup.append(c)
        else:
            outcomes[c.id] = [existence.unresolved_short()]

    lookups, cache_hits = await _lookups([c.lookup_key or "" for c in need_lookup], cl, cache)
    for c in need_lookup:
        r = lookups.get(c.lookup_key or "")
        if r is None:
            outcomes[c.id] = [existence.not_configured()]
            continue
        o = existence.from_lookup(c, r)
        outcomes[c.id] = [o]
        if o.signal == "found":
            cluster = r.clusters[0]
            clusters[c.id] = cluster
            outcomes[c.id].extend(metadata.check(c, cluster))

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

    degraded = any(o.signal == "budget_exhausted" for os_ in outcomes.values() for o in os_)
    misses = len({c.lookup_key for c in need_lookup}) - cache_hits
    log.info(
        "check: %d citations, %d lookups, %d cache hits, degraded=%s",
        len(results),
        misses,
        cache_hits,
        degraded,
    )
    signals = {c.id: [o.signal for o in outcomes.get(c.id, [])] for c in cites}
    return CheckRun(results, max(0, misses), cache_hits, degraded, signals, cites)
