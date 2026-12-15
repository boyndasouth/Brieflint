"""M1 measurement for DECISIONS D3/D7: fake reporters on a 50-item LePhantomCite sample.

Uses the aux_train split (D3: tuning/diagnostics only, never headline numbers). Sample: 25 rows
that contain a `non_existent_citation` plus 25 other rows, fixed seed. For every labelled cite:
  - did eyecite extract it, did the D7 shape pass catch it, or was it missed entirely?
  - what did C1 say (CourtListener status / D7 signal), and what is the final verdict?
For clean cites (no hallucination label), counts how many the D7 checks flag (false positives).

One live run, within budget: uses the CourtListener token from .env and the local cache.
Writes eval/reports/m1_reporter_probe.json and prints a summary.

Usage (from repo root):
    uv run --project backend python eval/m1_reporter_probe.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from brieflint.cache import open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.models import Paragraph
from brieflint.pipeline import run_checks
from brieflint.ratelimit import Budget, LimitConfig

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "eval" / "data" / "lephantomcite" / "aux_train.jsonl"
REPORT = ROOT / "eval" / "reports" / "m1_reporter_probe.json"
SEED = 20261214
D7_SIGNALS = {"no_such_reporter", "reporter_out_of_range"}


def prep_text(text: str) -> str:
    """D10-P7 (eval only): the dataset's markdown emphasis (*...*) splits case names."""
    return text.replace("*", "")


def core(cite: str) -> str:
    """'531 N.E.4th 224, 242 (7th Cir. 1988)' -> '531 N.E.4th 224'; keeps 'at' for short cites."""
    m = re.match(r"\s*(\d+\s+.+?\s+(?:at\s+)?\d+)", cite)
    return re.sub(r"\s+", " ", m.group(1) if m else cite).strip()


def sample(rows: list[dict], n_fake: int, n_other: int) -> list[dict]:
    rng = random.Random(SEED)

    def has_fake(r: dict) -> bool:
        return any("non_existent_citation" in v for v in r["list_hallucination_types"].values())

    fake = [r for r in rows if has_fake(r)]
    other = [r for r in rows if not has_fake(r)]
    return rng.sample(fake, n_fake) + rng.sample(other, n_other)


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN is not set.", file=sys.stderr)
        return 1
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line]
    picked = sample(rows, args.fake_rows, args.other_rows)

    budget = Budget(LimitConfig.from_env())
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    cl = CourtListener(token, budget, base_url=base_url)
    cache = open_cache()
    per_cite: list[dict] = []
    documents = [[Paragraph(id="p1", text=prep_text(row["text"]))] for row in picked]
    try:
        # One batched lookup for all rows' unique cache misses (not one request per row).
        runs = await run_checks(documents, cl=cl, cache=cache, depth="existence")  # C1/C2 (D19)
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()
    for i, (row, run) in enumerate(zip(picked, runs, strict=True)):
        by_core: dict[str, tuple] = {}
        for ex, res in zip(run.extracted, run.results, strict=True):
            by_core.setdefault(core(ex.matched_text), (ex, res))
        labels = row["list_hallucination_types"]
        for cite in row["citations_in_segment"]:
            types = labels.get(cite, [])
            if "optional" in types:
                continue
            hit = by_core.get(core(cite))
            ex, res = hit if hit else (None, None)
            per_cite.append(
                {
                    "row": i,
                    "label": types[0] if types else "clean",
                    "extracted_by": (
                        "missed" if ex is None else ("d7_shape" if ex.unknown_series else "eyecite")
                    ),
                    "kind": ex.kind if ex else None,
                    "signals": run.signals.get(ex.id, []) if ex else [],
                    "verdict": res.verdict if res else None,
                }
            )

    fake = [c for c in per_cite if c["label"] == "non_existent_citation"]
    clean = [c for c in per_cite if c["label"] == "clean"]
    clean_case = [c for c in clean if c["kind"] in ("full", "short", "id", "supra")]
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": "aux_train",
        "seed": SEED,
        "rows": len(picked),
        "courtlistener_requests": cl.requests_made,
        "courtlistener_429s": cl.throttled,
        "courtlistener_retries": cl.retries,
        "fake_citations": {
            "total": len(fake),
            "extracted_by": dict(Counter(c["extracted_by"] for c in fake)),
            "signals": dict(Counter(s for c in fake for s in c["signals"] or ["(none)"])),
            "verdicts": dict(Counter(str(c["verdict"]) for c in fake)),
            "unknown_reporter_from_courtlistener": sum(
                "unknown_reporter" in c["signals"] for c in fake
            ),
        },
        "clean_citations": {
            "total": len(clean),
            "case_citations_extracted": len(clean_case),
            "missed_by_extraction": sum(c["extracted_by"] == "missed" for c in clean),
            "flagged_by_d7": sum(bool(D7_SIGNALS & set(c["signals"])) for c in clean),
            "d7_shape_hits": sum(c["extracted_by"] == "d7_shape" for c in clean),
            "verdicts": dict(Counter(str(c["verdict"]) for c in clean)),
        },
        "per_citation": per_cite,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {k: v for k, v in report.items() if k != "per_citation"}
    print(json.dumps(summary, indent=2))
    print(f"Wrote {REPORT}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake-rows", type=int, default=25)
    parser.add_argument("--other-rows", type=int, default=25)
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
