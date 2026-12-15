"""Plan (offline, no API calls) the M3 live C3 sample on LePhantomCite aux_train (DECISIONS D3:
aux_train is for tuning/diagnostics, never headline numbers).

For a seeded sample of rows with a `misquote` label plus rows whose citations are all clean, it
runs Brieflint's extraction and quote attachment (D15) and reports:
  - misquote spans that get attached to a citation (C3 can only judge those);
  - clean quotes (owner citation labelled clean), for the false-alarm rate;
  - the live cost: Citation Lookup requests (<= 60 cites each, minus lookups already cached) plus
    one opinions request per distinct quoted case (an upper bound: some cites won't resolve).

    uv run --project backend python eval/m3_c3_sample_plan.py --misquote-rows 20 --clean-rows 20
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sqlite3
import sys
from pathlib import Path

from brieflint.cache import default_cache_dir
from brieflint.existence import local_check
from brieflint.extract import extract_document
from brieflint.models import Paragraph
from brieflint.quote_spans import attach_quotes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "eval" / "data" / "lephantomcite" / "aux_train.jsonl"
SEED = 20261215


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def row_kind(r: dict) -> str | None:
    labels = [x for v in r["list_hallucination_types"].values() for x in v]
    if "misquote" in labels:
        return "misquote"
    if not labels:
        return "clean"
    return None


def analyse(r: dict) -> dict:
    doc = extract_document([Paragraph(id="p1", text=prep_text(r["text"]))])
    by_id = {c.id: c for c in doc.citations}
    labelled = {core(k): v for k, v in r["list_hallucination_types"].items()}
    mis_spans = [
        _norm(k) for k, v in r["list_hallucinations"].items() if v == "misquote"
    ]
    out = {
        "misquote_spans": len(mis_spans),
        "misquote_attached": 0,
        "clean_quotes": 0,
        "quoted_cases": set(),
        "lookup_keys": set(),
    }
    for c in doc.citations:
        if c.kind == "full" and c.lookup_key and local_check(c) is None:
            out["lookup_keys"].add(c.lookup_key)
    for q in attach_quotes(doc.text, doc.citations):
        owner = by_id.get(q.owner or "")
        if owner is None or owner.kind in ("statute", "other") or q.ambiguous:
            continue
        full = (
            by_id.get(owner.resolves_to or "", owner) if owner.kind != "full" else owner
        )
        if full.kind != "full" or not full.lookup_key:
            continue  # short cite without its full cite in the excerpt: unverifiable, no fetch
        qn = _norm(q.text)
        is_mis = any(s and (s in qn or qn in s) for s in mis_spans)
        if is_mis:
            out["misquote_attached"] += 1
        elif not labelled.get(core(owner.matched_text)):
            out["clean_quotes"] += 1
        out["quoted_cases"].add(full.lookup_key)
    return out


def cached_lookups(keys: set[str]) -> set[str]:
    path = default_cache_dir() / "cache.sqlite"
    if not path.exists():
        return set()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {
            k
            for k in keys
            if con.execute(
                "SELECT 1 FROM citation_lookup WHERE citation = ?", (k,)
            ).fetchone()
        }
    finally:
        con.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--misquote-rows", type=int, default=20)
    ap.add_argument("--clean-rows", type=int, default=20)
    args = ap.parse_args()
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()]
    rng = random.Random(SEED)
    mis = [r for r in rows if row_kind(r) == "misquote"]
    clean = [
        r for r in rows if row_kind(r) == "clean" and re.search(r"[\"“]", r["text"])
    ]
    picked = rng.sample(mis, args.misquote_rows) + rng.sample(clean, args.clean_rows)
    totals = {"misquote_spans": 0, "misquote_attached": 0, "clean_quotes": 0}
    cases: set[str] = set()
    keys: set[str] = set()
    for r in picked:
        a = analyse(r)
        for k in totals:
            totals[k] += a[k]
        cases |= a["quoted_cases"]
        keys |= a["lookup_keys"]
    uncached = keys - cached_lookups(keys)
    lookups = math.ceil(len(uncached) / 60)
    print(
        json.dumps(
            {
                "rows": {
                    "misquote": args.misquote_rows,
                    "clean": args.clean_rows,
                    "available": {
                        "misquote": len(mis),
                        "clean_with_quotes": len(clean),
                    },
                },
                **totals,
                "lookup_keys": len(keys),
                "lookup_keys_uncached": len(uncached),
                "lookup_requests": lookups,
                "opinion_requests_max": len(cases),
                "total_requests_max": lookups + len(cases),
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
