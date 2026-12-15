"""M1 diagnostics: why clean citations in the probe sample are not `verified` (no live calls).

Replays the m1_reporter_probe sample (same split, seed and rows) from a cache database only:
cl=None, so nothing that isn't cached is looked up. Point --cache-db at a COPY of the cache
(e.g. the Turso replica file), never the live replica.

Writes aggregate counts to eval/reports/m1_clean_breakdown.json (committed) and per-citation
detail, which contains dataset text, to eval/data/derived/ (gitignored; D3: never redistribute).

Usage (from repo root):
    uv run --project backend python eval/m1_clean_breakdown.py --cache-db <copy-of-cache.db>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from brieflint.cache import SQLiteCache
from brieflint.metadata import name_similarity
from brieflint.models import Paragraph
from brieflint.pipeline import run_checks

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m1_reporter_probe as probe  # noqa: E402
from m1_reporter_probe import prep_text  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "eval" / "reports" / "m1_clean_breakdown.json"
DETAIL = ROOT / "eval" / "data" / "derived" / "m1_clean_breakdown_detail.json"
IGNORE = {"year_ok", "name_ok"}
# Citations labelled clean in LePhantomCite that are real errors in the source brief.
# Flagging them is a correct catch, not a false positive. Evidence in eval/README.md.
KNOWN_LABEL_ERRORS = {
    "833 F.2d 445": "source-brief typo: United States v. Beros is at 833 F.2d 455 (3d Cir. 1987)",
}


async def main_async(cache_db: Path) -> int:
    rows = [json.loads(x) for x in probe.DATA.read_text(encoding="utf-8").splitlines() if x]
    picked = probe.sample(rows, 25, 25)
    cache = SQLiteCache(cache_db)
    try:
        documents = [[Paragraph(id="p1", text=prep_text(row["text"]))] for row in picked]
        runs = await run_checks(documents, cl=None, cache=cache, depth="existence")  # C1/C2 (D19)
        keys = [e.lookup_key for run in runs for e in run.extracted if e.lookup_key]
        lookups = await cache.get_lookups(keys)
    finally:
        await cache.close()

    detail: list[dict] = []
    clean_total = 0
    for i, (row, run) in enumerate(zip(picked, runs, strict=True)):
        by_core: dict[str, tuple] = {}
        for ex, res in zip(run.extracted, run.results, strict=True):
            by_core.setdefault(probe.core(ex.matched_text), (ex, res))
        for cite in row["citations_in_segment"]:
            if row["list_hallucination_types"].get(cite):
                continue
            clean_total += 1
            hit = by_core.get(probe.core(cite))
            if hit is None:
                detail.append({"row": i, "cite": cite, "group": "missed by extraction"})
                continue
            ex, res = hit
            if res.verdict == "verified":
                continue
            signals = [s for s in run.signals[ex.id] if s not in IGNORE]
            lk = lookups.get(ex.lookup_key or "")
            candidates = [k.get("case_name") for k in (lk.clusters if lk else [])]
            detail.append(
                {
                    "row": i,
                    "cite": cite,
                    "verdict": res.verdict,
                    "known_label_error": KNOWN_LABEL_ERRORS.get(probe.core(cite)),
                    "group": f"{res.verdict}: {' + '.join(signals)}",
                    "brief_name": ex.case_name,
                    "brief_year": ex.year,
                    "courtlistener_status": lk.status if lk else None,
                    "courtlistener_names": candidates,
                    "courtlistener_dates": [
                        k.get("date_filed") for k in (lk.clusters if lk else [])
                    ],
                    "name_similarity": [
                        round(name_similarity(ex.case_name, [n]), 2) for n in candidates if n
                    ]
                    if ex.case_name
                    else [],
                    "is_wl_or_lexis": " WL " in f" {' '.join(ex.matched_text.split())} "
                    or "LEXIS" in ex.matched_text,
                }
            )

    groups: dict[str, list[dict]] = defaultdict(list)
    for d in detail:
        groups[d["group"]].append(d)
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": "m1_reporter_probe sample (aux_train, seed 20261214), replayed from cache",
        "clean_citations": clean_total,
        "not_verified": len(detail),
        "verdicts": dict(Counter(d.get("verdict", "missed") for d in detail)),
        "known_label_errors_flagged": sum(bool(d.get("known_label_error")) for d in detail),
        "problems_excluding_known_label_errors": sum(
            d.get("verdict") == "problem" and not d.get("known_label_error") for d in detail
        ),
        "groups": {g: len(v) for g, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))},
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    DETAIL.parent.mkdir(parents=True, exist_ok=True)
    DETAIL.write_text(json.dumps(detail, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Detail (dataset text, gitignored): {DETAIL}")
    print(Counter(d["group"] for d in detail))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache-db", type=Path, required=True)
    return asyncio.run(main_async(parser.parse_args().cache_db))


if __name__ == "__main__":
    raise SystemExit(main())
