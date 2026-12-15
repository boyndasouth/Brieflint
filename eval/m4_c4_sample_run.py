"""M4 item-10 live C4 sample on LePhantomCite aux_train (diagnostic only, DECISIONS D3).

Runs the full pipeline (C1-C4, real NLI model, Groq judge, no Gemini) on the rows chosen by
eval/m4_c4_sample_plan.py and reports, one by one:
  - every misattributed claim and what C4 said (catch = problem or warning);
  - every flag (problem or warning) on a CLEAN cite, with its claim, stage and key terms;
  - the key terms behind every flag, and how often the D22 key-term rule fired on clean cites;
  - the share of C4 decisions by stage, LLM calls, tokens, failures and downgrades;
  - live CourtListener requests actually used.
Hard caps: --max-requests (CourtListener) and --max-llm (Groq calls). Past a cap, a check reads
"limit reached" / unknown; it never goes over. Groq calls are spaced (8K tokens/min).
Opinions go to the cache, so a rerun costs no CourtListener requests.

The JSON report keeps row line numbers, cites, outcomes and key terms, not claim text. The console
also prints the claims of flagged clean cites (public benchmark text, for review).

    uv run --project backend --extra nli python eval/m4_c4_sample_run.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from brieflint import llm, proposition
from brieflint.cache import open_cache
from brieflint.claims import extract_claims
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import extract_document
from brieflint.models import Finding, Paragraph
from brieflint.nli import get_nli
from brieflint.pipeline import run_checks

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text
from m3_c3_sample_run import CappedBudget
from m4_c4_sample_plan import DATA, MISATTR, PLAN, labels_of

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "eval" / "reports" / "m4_c4_sample.json"
SPACING_S = 20.0

PROBLEM = {proposition.CONTRADICTED, proposition.NOT_ADDRESSED_CONFIRMED}
WARNING = {proposition.CONTRADICTED_WEAK, proposition.NOT_ADDRESSED}


def outcome_of(f: Finding | None, why_none: str) -> str:
    if f is None:
        return f"none: {why_none}"
    if f.summary in PROBLEM:
        return "problem"
    if f.summary in WARNING:
        return "warning"
    if f.summary == proposition.SUPPORTED:
        return "supports"
    return f"unknown: {f.summary}"


def capped_complete(cap: int, used: dict[str, int]) -> Callable[..., Awaitable[dict]]:
    last = [0.0]

    async def complete(model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]) -> dict:
        if not model.startswith("groq/"):
            raise RuntimeError("only Groq is approved for this run")
        if used["calls"] >= cap:
            raise RuntimeError(f"Groq call cap reached ({cap})")
        wait = SPACING_S - (time.monotonic() - last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        used["calls"] += 1
        last[0] = time.monotonic()
        return await llm._litellm_complete(model, msgs, fmt)

    return complete


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    os.environ["GEMINI_FALLBACK"] = "false"  # not approved, and untested
    os.environ["GEMINI_API_KEY"] = ""
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token or not os.environ.get("GROQ_API_KEY", "").strip():
        print("COURTLISTENER_TOKEN and GROQ_API_KEY must be set.", file=sys.stderr)
        return 1
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    lines = DATA.read_text(encoding="utf-8").splitlines()
    row_ids = [("misattributed", i) for i in plan["misattributed_rows"]] + [
        ("clean", i) for i in plan["clean_rows"]
    ]
    rows = [json.loads(lines[i]) for _, i in row_ids]
    documents = [[Paragraph(id="p1", text=prep_text(r["text"]))] for r in rows]

    from brieflint.ratelimit import LimitConfig

    budget = CappedBudget(LimitConfig.from_env(), args.max_requests, max_wait_s=3700.0)
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    cl = CourtListener(token, budget, base_url=base_url)
    cache = open_cache()
    used = {"calls": 0}
    started = datetime.now(UTC)
    try:
        runs = await run_checks(
            documents,
            cl=cl,
            cache=cache,
            max_opinion_fetches=10_000,
            nli=nli,
            llm_complete=capped_complete(args.max_llm, used),
        )
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()

    records: list[dict] = []
    flags: list[tuple[dict, str]] = []
    for (sample, line_no), row, docs, run in zip(row_ids, rows, documents, runs, strict=True):
        doc = extract_document(docs)
        claims = extract_claims(doc.text, doc.citations)
        results = {r.id: r for r in run.results}
        labelled = labels_of(row)
        for c in doc.citations:
            k = claims.get(c.id)
            if k is None:
                continue  # not a case cite
            types = labelled.get(core(c.matched_text), [])
            label = "misattributed" if MISATTR in types else ("other_label" if types else "clean")
            res = results[c.id]
            f = next((x for x in res.findings if x.check == "proposition"), None)
            why = k.skip or ("no case resolved" if res.resolved is None else "not checked")
            p = f.proposition if f else None
            rec = {
                "sample": sample,
                "line": line_no,
                "cite": c.matched_text,
                "label": label,
                "signal": k.signal,
                "strong": k.strong,
                "outcome": outcome_of(f, why),
                "stage": f.stage if f else "",
                "judge_label": p.label if p else "",
                "key_terms": [t.model_dump() for t in p.key_terms] if p else [],
                "evidence_verified": bool(f and f.evidence and f.evidence.verified),
                "verdict": res.verdict,
            }
            records.append(rec)
            if rec["outcome"] in ("problem", "warning") and label != "other_label":
                flags.append((rec, k.text))

    def tally(label: str) -> dict[str, int]:
        return dict(Counter(r["outcome"] for r in records if r["label"] == label).most_common())

    stages: Counter = Counter()
    downgrades: Counter = Counter()
    failures: Counter = Counter()
    tokens_in = tokens_out = 0
    for run in runs:
        stages.update(run.stages)
        downgrades.update(run.llm_downgrades)
        failures.update(run.llm_failures)
        tokens_in += run.llm_tokens_in
        tokens_out += run.llm_tokens_out
    clean = [r for r in records if r["label"] == "clean"]
    report = {
        "created": started.isoformat(timespec="seconds"),
        "plan": PLAN.name,
        "rows": {
            "misattributed": len(plan["misattributed_rows"]),
            "clean": len(plan["clean_rows"]),
        },
        "courtlistener": {
            "requests": cl.requests_made,
            "throttled_429": cl.throttled,
            "cap": args.max_requests,
        },
        "llm": {
            "groq_calls": used["calls"],
            "cap": args.max_llm,
            "failures": dict(failures),
            "downgrades": dict(downgrades),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
        },
        "stages": dict(stages),
        "misattributed": tally("misattributed"),
        "clean": tally("clean"),
        "clean_key_term_rule_fired": sum(
            1 for r in clean if r["outcome"] == "problem" and r["judge_label"] == "not_addressed"
        ),
        "records": records,
    }
    REPORT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps({k: v for k, v in report.items() if k != "records"}, indent=1))
    print("\nMisattributed claims:")
    for r in records:
        if r["label"] == "misattributed":
            terms = ", ".join(f"{t['term']} ({t['hits']})" for t in r["key_terms"])
            print(f"  line {r['line']} {r['cite']}: {r['outcome']} [{r['stage']}] terms: {terms}")
    print("\nFlags on clean cites:")
    for r, claim in flags:
        if r["label"] == "clean":
            terms = ", ".join(f"{t['term']} ({t['hits']})" for t in r["key_terms"])
            print(f"  line {r['line']} {r['cite']}: {r['outcome']} [{r['stage']}] terms: {terms}")
            print(f"    claim: {claim}")
    print(f"-> {REPORT}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-requests", type=int, default=56)
    ap.add_argument("--max-llm", type=int, default=74)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
