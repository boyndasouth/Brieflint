"""M3 live C3 sample on LePhantomCite aux_train (diagnostic only, DECISIONS D3).

Runs the full pipeline (C1-C3) on the rows chosen by eval/m3_c3_sample_plan.py and reports:
  - misquote recall, problem and warning counted separately;
  - every warning/problem on a CLEAN quote, with its diff (false-alarm guard, like D7);
  - quotes that came back unknown, by reason;
  - live requests actually used (hard stop at --max-requests: further quotes are "limit reached").
Responses go to the cache, so a rerun costs nothing. Thresholds are NOT tuned here (D14).

The JSON report keeps row line numbers and quote offsets into the public dataset, not the text.
The console shows the diffs for clean-quote alarms (public benchmark text, for review).

    uv run --project backend python eval/m3_c3_sample_run.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from brieflint.cache import open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import extract_document
from brieflint.models import Finding, Paragraph
from brieflint.pipeline import run_checks
from brieflint.quote_spans import attach_quotes
from brieflint.quotes import MSG_FAIL
from brieflint.ratelimit import Budget, BudgetExhausted, LimitConfig
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text
from m3_c3_sample_plan import DATA, PLAN, is_misquote, misquote_spans

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "eval" / "reports" / "m3_c3_sample.json"


class CappedBudget(Budget):
    """The normal limiter plus a hard cap on requests for this run (approved spend)."""

    def __init__(self, config: LimitConfig, cap: int, **kw) -> None:
        super().__init__(config, **kw)
        self.cap = cap
        self.used = 0

    def _take(self) -> None:
        if self.used >= self.cap:
            raise BudgetExhausted("run cap reached")
        self.used += 1

    async def acquire_lookup(self, citations: int) -> None:
        self._take()
        await super().acquire_lookup(citations)

    async def acquire_request(self) -> None:
        self._take()
        await super().acquire_request()


def outcome_of(f: Finding | None, why_none: str) -> str:
    if f is None:
        return f"unknown: {why_none}"
    if f.status == "pass":
        return "pass"
    if f.status == "fail":
        return "problem" if f.summary == MSG_FAIL else "warning"
    return f"unknown: {f.summary}"


def diff_text(f: Finding) -> str:
    def mark(text: str, left: str, right: str) -> str:
        c = text.rstrip()
        return f"{left}{c}{right}{text[len(c) :]}" if c else ""

    out = []
    for d in f.quote.diff if f.quote else []:
        if d.op == "equal":
            out.append(d.brief)
        elif d.op == "gap":
            out.append(" … ")
        elif d.op == "insert":
            out.append(mark(d.opinion, "{+", "+}"))
        elif d.op == "delete":
            out.append(mark(d.brief, "[-", "-]"))
        else:
            out.append(mark(d.brief, "[-", "-]") + mark(d.opinion, "{+", "+}"))
    return "".join(out)


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN is not set.", file=sys.stderr)
        return 1
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    lines = DATA.read_text(encoding="utf-8").splitlines()
    row_ids = [("misquote", i) for i in plan["misquote_rows"]] + [
        ("clean", i) for i in plan["clean_rows"]
    ]
    rows = [json.loads(lines[i]) for _, i in row_ids]
    documents = [[Paragraph(id="p1", text=prep_text(r["text"]))] for r in rows]

    # Wait out the hourly window instead of degrading (the cap above is the real limit).
    budget = CappedBudget(LimitConfig.from_env(), args.max_requests, max_wait_s=3700.0)
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    cl = CourtListener(token, budget, base_url=base_url)
    cache = open_cache()
    started = datetime.now(UTC)
    try:
        runs = await run_checks(
            documents, cl=cl, cache=cache, max_opinion_fetches=10_000
        )
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()

    records = []
    alarms = []
    for (sample, line_no), row, docs, run in zip(
        row_ids, rows, documents, runs, strict=True
    ):
        doc = extract_document(docs)
        by_id = {c.id: c for c in doc.citations}
        results = {r.id: r for r in run.results}
        labelled = {core(k): v for k, v in row["list_hallucination_types"].items()}
        spans = misquote_spans(row)
        for q in attach_quotes(doc.text, doc.citations):
            owner = by_id.get(q.owner or "")
            full = None
            if owner is not None:
                full = (
                    owner
                    if owner.kind == "full"
                    else by_id.get(owner.resolves_to or "")
                )
            if is_misquote(q.text, spans):
                label = "misquote"
            elif owner is not None and (
                labelled.get(core(owner.matched_text))
                or (full is not None and labelled.get(core(full.matched_text)))
            ):
                label = "other_label"
            else:
                label = "clean"
            finding = None
            why = "no owning citation"
            if owner is not None and owner.kind in ("statute", "other"):
                why = "owned by a non-case cite"
            elif owner is not None:
                res = results[owner.id]
                finding = next(
                    (
                        f
                        for f in res.findings
                        if f.check == "quote"
                        and f.quote
                        and f.quote.brief_text == q.text
                    ),
                    None,
                )
                why = (
                    "full cite cut from the excerpt"
                    if full is None or full.kind != "full"
                    else f"case not resolved (cite {res.verdict})"
                )
            out = outcome_of(finding, why)
            rec = {
                "sample": sample,
                "line": line_no,
                "start": q.start,
                "end": q.end,
                "words": len(q.text.split()),
                "label": label,
                "outcome": out,
                "confidence": finding.confidence if finding else None,
                "opinion_type": finding.quote.opinion_type
                if finding and finding.quote
                else "",
            }
            records.append(rec)
            if label == "clean" and out in ("problem", "warning"):
                alarms.append((rec, finding))

    def tally(label: str) -> dict[str, int]:
        return dict(
            Counter(r["outcome"] for r in records if r["label"] == label).most_common()
        )

    mis = [r for r in records if r["label"] == "misquote"]
    checked_mis = [r for r in mis if not r["outcome"].startswith("unknown")]
    clean = [r for r in records if r["label"] == "clean"]
    checked_clean = [r for r in clean if not r["outcome"].startswith("unknown")]
    report = {
        "created": started.isoformat(timespec="seconds"),
        "plan": PLAN.name,
        "rows": {
            "misquote": len(plan["misquote_rows"]),
            "clean": len(plan["clean_rows"]),
        },
        "requests": {
            "total": cl.requests_made,
            "throttled_429": cl.throttled,
            "retries": cl.retries,
            "opinion_requests": sum(r.opinion_requests for r in runs),
            "opinion_cache_hits": sum(r.opinion_cache_hits for r in runs),
            "lookups_requested": sum(r.lookups_requested for r in runs),
        },
        "misquote": {
            "quotes": len(mis),
            "checked": len(checked_mis),
            "problem": sum(r["outcome"] == "problem" for r in mis),
            "warning": sum(r["outcome"] == "warning" for r in mis),
            "pass": sum(r["outcome"] == "pass" for r in mis),
            "outcomes": tally("misquote"),
        },
        "clean": {
            "quotes": len(clean),
            "checked": len(checked_clean),
            "problem": sum(r["outcome"] == "problem" for r in clean),
            "warning": sum(r["outcome"] == "warning" for r in clean),
            "pass": sum(r["outcome"] == "pass" for r in clean),
            "outcomes": tally("clean"),
        },
        "other_label": {"outcomes": tally("other_label")},
        "quotes": records,
    }
    REPORT.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "quotes"}, indent=1))
    print(f"\nClean-quote alarms: {len(alarms)}")
    for rec, f in alarms:
        print(
            f"\n- line {rec['line']} [{rec['start']}:{rec['end']}] {rec['outcome']} "
            f"({rec['words']} words, score {rec['confidence']}, {rec['opinion_type']})"
        )
        print(f"  {f.summary}")
        print(f"  Diff: {diff_text(f)}")
    print(f"\n-> {REPORT}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-requests", type=int, default=60)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
