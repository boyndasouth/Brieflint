"""Replay the M4 item-10 C4 sample from the cache after code changes (no CourtListener request).

Runs the full pipeline on the plan's rows with cl=None (lookups and opinions come from the
cache only), the real NLI model, and a judge that answers from a local answer cache
(eval/data/m4_llm_answers.json, gitignored: it holds public benchmark claims and opinion
passages). A judge prompt not in that cache is sent to Groq only if its claim is selected with
--live (a substring of the claim, or "line:cite" for every claim of that cite) and the --max-llm
cap isn't reached; otherwise the judge "fails" and the claim's outcome is carried over from the
live sample report (eval/reports/m4_c4_sample.json), marked "carried".

Writes eval/reports/m4_c4_sample_replay.json (before/after per cite, no claim text) and
eval/data/m4_c4_sample_detail.json (claims, passages, rationales, quotes: for review only).

    uv run --project backend --extra nli python eval/m4_c4_sample_replay.py --max-llm 0
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from brieflint import llm
from brieflint.cache import open_cache
from brieflint.claims import extract_claims
from brieflint.extract import extract_document
from brieflint.models import Paragraph
from brieflint.nli import get_nli
from brieflint.pipeline import run_checks

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text
from m4_c4_sample_plan import DATA, MISATTR, PLAN, labels_of
from m4_c4_sample_run import (
    SPACING_S,
    answer_key,
    judge_answers,
    judge_header,
    judged_citation,
    load_answers,
    outcome_of,
    save_answer,
)

ROOT = Path(__file__).resolve().parent.parent
BEFORE = ROOT / "eval" / "reports" / "m4_c4_sample.json"
REPORT = ROOT / "eval" / "reports" / "m4_c4_sample_replay.json"
DETAIL = ROOT / "eval" / "data" / "m4_c4_sample_detail.json"
JUDGE_UNAVAILABLE = "judge not re-run"


def replay_complete(
    answers: dict[str, Any],
    live: list[str],
    cap: int,
    used: dict[str, Any],
    not_rerun: list[str],
    skip_case: list[str],
) -> Callable[..., Awaitable[dict]]:
    last = [0.0]

    async def complete(model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]) -> dict:
        k = answer_key(model, msgs)
        if k in answers:
            used["replayed"] += 1
            used.setdefault("keys", []).append(k)
            return answers[k]["response"]
        user = msgs[-1]["content"]
        case_line = user.split("\nCited case: ", 1)[-1].split("\n", 1)[0]
        if not any(s in user for s in live) or any(x in case_line for x in skip_case):
            used["not_selected"] += 1
            not_rerun.append(user)
            raise RuntimeError(JUDGE_UNAVAILABLE)
        if not model.startswith("groq/"):
            raise RuntimeError("only Groq is approved")
        if used["calls"] >= cap:
            used["over_cap"] += 1
            not_rerun.append(user)
            print("selected, over cap:", user.split("\n\nPassages", 1)[0][:160], file=sys.stderr)
            raise RuntimeError(f"Groq call cap reached ({cap})")
        wait = SPACING_S - (time.monotonic() - last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        used["calls"] += 1
        last[0] = time.monotonic()
        resp = await llm._litellm_complete(model, msgs, fmt)
        save_answer(answers, k, msgs, resp)
        used.setdefault("keys", []).append(k)
        used.setdefault("live_keys", []).append(k)
        return resp

    return complete


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    os.environ["GEMINI_FALLBACK"] = "false"
    os.environ["GEMINI_API_KEY"] = ""
    logging.getLogger("eyecite.helpers").setLevel(logging.ERROR)
    if args.max_llm and not os.environ.get("GROQ_API_KEY", "").strip():
        print("GROQ_API_KEY must be set for --max-llm > 0.", file=sys.stderr)
        return 1
    if not os.environ.get("GROQ_API_KEY", "").strip():
        os.environ["GROQ_API_KEY"] = "replay-only"  # providers() needs a key; no call is made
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
    answers = load_answers()

    # --live "line:cite" selects every claim of that cite: resolve to claim texts.
    live: list[str] = []
    for sel in args.live:
        line, _, cite = sel.partition(":")
        if line.isdigit() and cite:
            row = json.loads(lines[int(line)])
            doc = extract_document([Paragraph(id="p1", text=prep_text(row["text"]))])
            ks = extract_claims(doc.text, doc.citations)
            live += [
                ks[c.id].text
                for c in doc.citations
                if c.matched_text == cite and c.id in ks and ks[c.id].text
            ]
        else:
            live.append(sel)

    used: dict[str, Any] = Counter()
    not_rerun: list[str] = []
    cache = open_cache()
    try:
        runs = await run_checks(
            documents,
            cl=None,
            cache=cache,
            max_opinion_fetches=10_000,
            nli=nli,
            llm_complete=replay_complete(
                answers, live, args.max_llm, used, not_rerun, args.skip_case
            ),
        )
    finally:
        await cache.close()

    before: dict[tuple[int, str], list[dict]] = {}
    for r in json.loads(BEFORE.read_text(encoding="utf-8"))["records"]:
        before.setdefault((r["line"], r["cite"]), []).append(r)
    seen: Counter = Counter()
    raw = judge_answers(answers, used.get("keys", []))
    live_heads = set(judge_answers(answers, used.get("live_keys", [])))
    records, detail = [], []
    for (sample, line_no), row, docs, run in zip(row_ids, rows, documents, runs, strict=True):
        doc = extract_document(docs)
        claims = extract_claims(doc.text, doc.citations)
        results = {r.id: r for r in run.results}
        labelled = labels_of(row)
        for c in doc.citations:
            k = claims.get(c.id)
            if k is None:
                continue
            types = labelled.get(core(c.matched_text), [])
            label = "misattributed" if MISATTR in types else ("other_label" if types else "clean")
            res = results[c.id]
            f = next((x for x in res.findings if x.check == "proposition"), None)
            why = k.skip or ("no case resolved" if res.resolved is None else "not checked")
            p = f.proposition if f else None
            n = seen[(line_no, c.matched_text)]
            seen[(line_no, c.matched_text)] += 1
            prev = before.get((line_no, c.matched_text), [])
            b = prev[n] if n < len(prev) else {}
            after = outcome_of(f, why)
            carried = False
            head = judge_header(k.text, judged_citation(res, c)) if k.text else ""
            # The judge wasn't re-run for this claim: keep the live sample's outcome.
            if b and k.text and any(k.text in u for u in not_rerun):
                after, carried = b.get("outcome", after), True
            rec = {
                "sample": sample,
                "line": line_no,
                "cite": c.matched_text,
                "label": label,
                "before": b.get("outcome", ""),
                "after": after,
                "carried": carried,
                "stage": f.stage if f else "",
                "judge_label": p.label if p else "",
                "key_terms": [t.model_dump() for t in p.key_terms] if p else [],
                "evidence_verified": bool(f and f.evidence and f.evidence.verified),
                "rejudged_live": head in live_heads,
                "judge": raw.get(head, {}),
            }
            records.append(rec)
            detail.append(
                {
                    **rec,
                    "claim": k.text,
                    "signal": k.signal,
                    "strong": k.strong,
                    "where": k.where,
                    "skip": k.skip,
                    "rationale": p.rationale if p else "",
                    "evidence": f.evidence.snippet if f and f.evidence else "",
                    "passage": p.passage_text if p else "",
                }
            )
    changed = [r for r in records if r["before"] != r["after"]]
    downgrades: Counter = Counter()
    for run in runs:
        downgrades.update(run.llm_downgrades)
    report = {
        "courtlistener_requests": 0,
        "groq_calls": used["calls"],
        "answers_replayed": used["replayed"],
        "judge_not_rerun": used["not_selected"] + used["over_cap"],
        "selected_but_over_cap": used["over_cap"],
        "downgrades": dict(downgrades),
        "changed": changed,
        "records": records,
    }
    REPORT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    DETAIL.write_text(json.dumps(detail, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("records", "changed")}))
    print("\nChanged outcomes:")
    for r in changed:
        print(f"  line {r['line']} {r['cite']} [{r['label']}]: {r['before']} -> {r['after']}")
    print(f"-> {REPORT}\n-> {DETAIL}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", nargs="*", default=[], help='claim substring or "line:cite"')
    ap.add_argument("--max-llm", type=int, default=0)
    ap.add_argument("--skip-case", nargs="*", default=[], help="never re-judge these case names")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
