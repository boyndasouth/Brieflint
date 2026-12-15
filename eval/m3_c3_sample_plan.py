"""Plan (offline, no API calls) the M3 live C3 sample on LePhantomCite aux_train (DECISIONS D3:
aux_train is for tuning/diagnostics, never headline numbers).

Sample = N misquote rows whose misquote C3 CAN check (the quote is attached to a citation whose
full cite is in the excerpt) + M clean rows with quotation marks, each drawn with a fixed seed.
It reports why the other aux_train misquotes can't be checked, and the live cost:
  - Citation Lookup requests: ceil(uncached unique cites / 60);
  - opinion requests: one per distinct quoted case, minus cases whose lookup AND opinions are
    already cached, and minus cached lookups that don't resolve to one case (upper bound).
If the cost is over --max-requests, misquote rows are dropped (last drawn first) until it fits.
The plan (row line numbers, seeds, cost) is written to eval/reports/m3_c3_sample_plan.json for
eval/m3_c3_sample_run.py.

    uv run --project backend python eval/m3_c3_sample_plan.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from brieflint.cache import Cache, open_cache
from brieflint.existence import local_check
from brieflint.extract import ExtractedCitation, extract_document
from brieflint.models import Paragraph
from brieflint.quote_spans import Quote, attach_quotes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "eval" / "data" / "lephantomcite" / "aux_train.jsonl"
PLAN = ROOT / "eval" / "reports" / "m3_c3_sample_plan.json"
SEED_CLEAN = 20261215
SEED_MISQUOTE = 20261216
LOOKUP_BATCH = 60


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def row_kind(r: dict) -> str | None:
    labels = [x for v in r["list_hallucination_types"].values() for x in v]
    if "misquote" in labels:
        return "misquote"
    if not labels:
        return "clean"
    return None


def misquote_spans(r: dict) -> list[str]:
    return [norm(k) for k, v in r["list_hallucinations"].items() if v == "misquote" and norm(k)]


def is_misquote(quote_text: str, spans: list[str]) -> bool:
    qn = norm(quote_text)
    return bool(qn) and any(s in qn or qn in s for s in spans)


def analyse(r: dict) -> dict:
    """Quotes C3 would check in this row, and why each misquote span is or isn't checkable."""
    doc = extract_document([Paragraph(id="p1", text=prep_text(r["text"]))])
    by_id = {c.id: c for c in doc.citations}
    labelled = {core(k): v for k, v in r["list_hallucination_types"].items()}
    spans = misquote_spans(r)
    out = {
        "span_reasons": Counter(),
        "misquote_checkable": 0,
        "clean_quotes": 0,
        "quoted_cases": set(),
        "lookup_keys": set(),
    }
    for c in doc.citations:
        if c.kind == "full" and c.lookup_key and local_check(c) is None:
            out["lookup_keys"].add(c.lookup_key)
    quotes = attach_quotes(doc.text, doc.citations)
    for s in spans:
        hits = [q for q in quotes if is_misquote(q.text, [s])]
        out["span_reasons"][_span_reason(hits, by_id)] += 1
    for q in quotes:
        full = _full_owner(q, by_id)
        if full is None:
            continue
        if is_misquote(q.text, spans):
            out["misquote_checkable"] += 1
        else:
            owner = by_id[q.owner]
            if labelled.get(core(owner.matched_text)) or labelled.get(core(full.matched_text)):
                continue  # quote owned by a cite with another label: neither clean nor misquote
            out["clean_quotes"] += 1
        out["quoted_cases"].add(full.lookup_key)
    return out


def _full_owner(q: Quote, by_id: dict[str, ExtractedCitation]) -> ExtractedCitation | None:
    owner = by_id.get(q.owner or "")
    if owner is None or q.ambiguous or owner.kind in ("statute", "other"):
        return None
    full = owner if owner.kind == "full" else by_id.get(owner.resolves_to or "")
    if full is None or full.kind != "full" or not full.lookup_key:
        return None
    return full


def _span_reason(hits: list[Quote], by_id: dict[str, ExtractedCitation]) -> str:
    if not hits:
        return "not in quotation marks"
    q = hits[0]
    if q.ambiguous:
        return "owner ambiguous"
    owner = by_id.get(q.owner or "")
    if owner is None:
        return "no owning citation"
    if owner.kind in ("statute", "other"):
        return "owned by a non-case cite"
    if _full_owner(q, by_id) is None:
        return "full cite cut from the excerpt"
    return "checkable"


async def estimate(cache: Cache, keys: set[str], cases: set[str]) -> dict:
    cached = await cache.get_lookups(sorted(keys | cases))
    uncached = keys - cached.keys()
    opinion_max = 0
    for key in cases:
        hit = cached.get(key)
        if hit is None:
            opinion_max += 1  # unknown until looked up: assume it resolves
            continue
        if hit.status != 200 or len(hit.clusters) != 1:
            continue  # not found / ambiguous: C3 doesn't fetch
        cid = hit.clusters[0].get("id")
        if cid is None or not await cache.get_opinions([cid]):
            opinion_max += 1
    lookups = math.ceil(len(uncached) / LOOKUP_BATCH)
    return {
        "lookup_keys": len(keys),
        "lookup_keys_uncached": len(uncached),
        "lookup_requests": lookups,
        "opinion_requests_max": opinion_max,
        "total_requests_max": lookups + opinion_max,
    }


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    lines = DATA.read_text(encoding="utf-8").splitlines()
    rows = {i: json.loads(line) for i, line in enumerate(lines) if line.strip()}
    mis_ids = [i for i, r in rows.items() if row_kind(r) == "misquote"]
    clean_ids = [
        i for i, r in rows.items() if row_kind(r) == "clean" and re.search(r"[\"“]", r["text"])
    ]
    info = {i: analyse(rows[i]) for i in mis_ids}
    reasons: Counter = Counter()
    for a in info.values():
        reasons += a["span_reasons"]
    checkable = [i for i in mis_ids if info[i]["misquote_checkable"]]
    random.Random(SEED_MISQUOTE).shuffle(checkable)
    picked_clean = random.Random(SEED_CLEAN).sample(clean_ids, args.clean_rows)
    for i in picked_clean:
        info[i] = analyse(rows[i])

    n = min(args.misquote_rows, len(checkable))
    cache = open_cache()
    try:
        while True:
            picked_mis = checkable[:n]
            keys: set[str] = set()
            cases: set[str] = set()
            for i in picked_mis + picked_clean:
                keys |= info[i]["lookup_keys"]
                cases |= info[i]["quoted_cases"]
            cost = await estimate(cache, keys, cases)
            if cost["total_requests_max"] <= args.max_requests or n == 0:
                break
            n -= 1
    finally:
        await cache.close()

    total_spans = sum(reasons.values())
    plan = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": "aux_train.jsonl",
        "seed_misquote": SEED_MISQUOTE,
        "seed_clean": SEED_CLEAN,
        "max_requests": args.max_requests,
        "aux_train_misquote": {
            "rows": len(mis_ids),
            "spans": total_spans,
            "span_reasons": dict(reasons.most_common()),
            "share_full_cite_cut": round(
                reasons["full cite cut from the excerpt"] / total_spans, 3
            ),
            "checkable_rows": len(checkable),
        },
        "misquote_rows": picked_mis,
        "clean_rows": picked_clean,
        "misquote_quotes": sum(info[i]["misquote_checkable"] for i in picked_mis),
        "clean_quotes": sum(info[i]["clean_quotes"] for i in picked_mis + picked_clean),
        "cost": cost,
    }
    PLAN.write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in plan.items() if not k.endswith("_rows")}, indent=1))
    print(f"misquote rows: {len(picked_mis)}  clean rows: {len(picked_clean)}  -> {PLAN}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--misquote-rows", type=int, default=20)
    ap.add_argument("--clean-rows", type=int, default=20)
    ap.add_argument("--max-requests", type=int, default=60)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
