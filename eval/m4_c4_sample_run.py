"""M4 item-10 live C4 sample on LePhantomCite aux_train (diagnostic only, DECISIONS D3).

Runs the full pipeline (C1-C4, real NLI model, Groq judge, no Gemini) on the rows chosen by
eval/m4_c4_sample_plan.py and reports, one by one:
  - every misattributed claim and what C4 said (catch = problem or warning);
  - every flag (problem or warning) on a CLEAN cite, with its claim, stage and key terms;
  - the key terms behind every flag, and how often the D22 key-term rule fired on clean cites;
  - the share of C4 decisions by stage, LLM calls, tokens, failures and downgrades;
  - live CourtListener requests actually used.
  - why cites had no case to check ("none: no case resolved"), by C1 reason: that is C1
    coverage, not C4, and it shrinks the sample.
Hard caps: --max-requests (CourtListener) and --max-llm (Groq calls). Past a cap, a check reads
"limit reached" / unknown; it never goes over. Only requests actually sent count: cached lookups
and opinions cost nothing. Groq calls are spaced (8K tokens/min).

Preflight (before any CourtListener request or Groq call): works out from the local cache how
many requests the run still needs (new lookups + uncached opinions, plus one opinion per cite
whose lookup isn't cached yet: an upper bound) and how many Groq calls at most, then asks the
API Usage endpoint (its own throttle; it doesn't use the "user" quota) and refuses to start
unless the "user" day window covers the requests and the hour window covers the first hour's
share (min(requests, hourly limit)); the run waits for the hour window past that.
--dry-run prints the plan and the usage check, and stops. --offline skips the usage check too:
no CourtListener or Groq call (a Turso cache, if configured, still syncs on open and close).
Groq: its rate-limit headers (x-ratelimit-remaining-requests = requests left today, per model)
come only with completions, so the preflight can't read them without spending a call. The run
reads them from every judge response and stops calling Groq once what's left today is less
than what the run may still need.

The JSON report keeps row line numbers, cites, outcomes, key terms and, for every judged claim, the
judge's raw answer (label, passage id, evidence quote, rationale; kept even when the pipeline
downgrades it), not claim text. Every judge exchange (prompt with claim and passages, response)
also goes to eval/data/m4_llm_answers.json (gitignored), so eval/m4_c4_sample_replay.py can
replay the run without calls. The console prints the claims of flagged clean cites (public
benchmark text, for review).

    uv run --project backend --extra nli python eval/m4_c4_sample_run.py --dry-run
    uv run --project backend --extra nli python eval/m4_c4_sample_run.py
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from brieflint import llm, pipeline, proposition
from brieflint.cache import Cache, open_cache
from brieflint.claims import extract_claims
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener, LookupResult
from brieflint.extract import extract_document
from brieflint.models import Finding, Paragraph
from brieflint.nli import get_nli
from brieflint.pipeline import run_checks
from brieflint.ratelimit import LimitConfig

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "scripts"))
from cl_usage import fetch_usage
from m1_reporter_probe import core, prep_text
from m3_c3_sample_run import CappedBudget
from m4_c4_sample_plan import DATA, MISATTR, PLAN, labels_of

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "eval" / "reports" / "m4_c4_sample.json"
ANSWERS = ROOT / "eval" / "data" / "m4_llm_answers.json"
SPACING_S = 20.0

PROBLEM = {proposition.CONTRADICTED, proposition.NOT_ADDRESSED_CONFIRMED}
WARNING = {proposition.CONTRADICTED_WEAK, proposition.NOT_ADDRESSED}
NO_CASE = "none: no case resolved"

# Why a cite had no case (C1 signals), in plain words. Order = priority when a cite has several.
C1_REASONS = {
    "budget_exhausted": "lookup not done: checking limit (budget, not coverage)",
    "lookup_error": "lookup failed (network/server error)",
    "not_found": "not found on CourtListener (well-covered reporter)",
    "not_found_uncovered": "not found (reporter CourtListener covers only partly)",
    "vendor_unindexed": "WL/LEXIS cite (CourtListener doesn't index these)",
    "ambiguous": "cite matches more than one case",
    "unknown_reporter": "CourtListener couldn't parse the cite",
    "no_such_reporter": "no such reporter (D7)",
    "reporter_out_of_range": "year outside the reporter's dates (D7)",
    "unresolved_short": "short form whose full cite isn't in the excerpt",
    "not_configured": "lookup not run",
}


def unresolved_reason(signals: list[str]) -> str:
    for sig in C1_REASONS:
        if sig in signals:
            return C1_REASONS[sig]
    return "other: " + ",".join(signals)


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


def answer_key(model: str, msgs: list[dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps([model, msgs], ensure_ascii=False).encode()).hexdigest()


def load_answers() -> dict[str, Any]:
    return json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}


def save_answer(answers: dict[str, Any], key: str, msgs: list[dict[str, str]], resp: dict) -> None:
    answers[key] = {"prompt": llm.PROMPT_VERSION, "user": msgs[-1]["content"], "response": resp}
    ANSWERS.parent.mkdir(parents=True, exist_ok=True)
    ANSWERS.write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding="utf-8")


def judge_answers(answers: dict[str, Any], keys: list[str]) -> dict[str, dict]:
    """Raw judge answer per "Statement: … Cited case: …" header, for the given answer keys."""
    out: dict[str, dict] = {}
    for k in keys:
        e = answers.get(k)
        if not e:
            continue
        head = e["user"].split("\n\nPassages from the opinion:", 1)[0]
        try:
            data = json.loads(e["response"]["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError):
            data = {"error": "unparsable response"}
        out[head] = data
    return out


def judge_header(claim: str, citation: str) -> str:
    return f"Statement: {claim}\nCited case: {citation}"


def judged_citation(res: Any, c: Any) -> str:
    """The citation string C4 gives the judge (the resolved case's name, else the cite)."""
    return (res.resolved.case_name if res.resolved else "") or c.full_text


def groq_headers(resp: Any) -> dict[str, str]:
    """x-ratelimit-* headers LiteLLM kept from Groq's response (keys may carry "llm_provider-")."""
    hidden = getattr(resp, "_hidden_params", None) or {}
    raw = hidden.get("additional_headers") or {}
    out = {}
    for k, v in raw.items():
        key = str(k).lower().removeprefix("llm_provider-")
        if key.startswith("x-ratelimit-"):
            out[key] = str(v)
    return out


def capped_complete(
    cap: int, need: int, used: dict[str, Any], answers: dict[str, Any]
) -> Callable[..., Awaitable[dict]]:
    """Groq only, spaced, at most `cap` calls. After each response, if Groq says fewer requests
    are left today than this run may still need, stop calling (the rest read "unknown")."""
    last = [0.0]

    async def complete(model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]) -> dict:
        import litellm

        if not model.startswith("groq/"):
            raise RuntimeError("only Groq is approved for this run")
        if used["calls"] >= cap:
            raise RuntimeError(f"Groq call cap reached ({cap})")
        if used.get("stopped"):
            raise RuntimeError(used["stopped"])
        wait = SPACING_S - (time.monotonic() - last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        used["calls"] += 1
        last[0] = time.monotonic()
        resp = await litellm.acompletion(
            model=model,
            messages=msgs,
            temperature=0,
            response_format=fmt,
            timeout=llm.TIMEOUT_S,
            num_retries=0,
        )
        headers = groq_headers(resp)
        if headers:
            used["headers"] = headers
        left = headers.get("x-ratelimit-remaining-requests", "")
        still = min(cap, need) - used["calls"]
        if left.isdigit() and int(left) < still:
            used["stopped"] = (
                f"Groq has {left} requests left today, fewer than the {still} this run may still"
                " need: stopped calling Groq"
            )
            print(used["stopped"], file=sys.stderr)
        dumped = resp.model_dump()
        key = answer_key(model, msgs)
        save_answer(answers, key, msgs, dumped)
        used.setdefault("keys", []).append(key)
        return dumped

    return complete


async def plan_run(documents: list[list[Paragraph]], cache: Cache, batch: int) -> dict:
    """Offline: what this run still needs from CourtListener and Groq, given the cache."""
    docs = [extract_document(d) for d in documents]
    prepared = [pipeline._prepare(d.citations) for d in docs]
    keys = list(dict.fromkeys(c.lookup_key for _, need in prepared for c in need if c.lookup_key))
    cached = await cache.get_lookups(keys)
    lookups = {
        k: LookupResult(k, "ok", v.status, v.clusters, v.error_message, from_cache=True)
        for k, v in cached.items()
    }
    new_keys = {k for k in keys if k not in cached}
    cids: set[int] = set()  # resolved cases C3/C4 will read
    unknown: set[str] = set()  # lookup not cached yet: assume one opinion request each
    claims_n = c4_n = groq_max = 0
    no_case: Counter = Counter()
    for doc, (outcomes, need) in zip(docs, prepared, strict=True):
        res = pipeline._resolve(doc, outcomes, need, lookups)
        by_id = {c.id: c for c in doc.citations}

        def key_of(c: Any, by_id: dict = by_id) -> str:
            full = c if c.kind == "full" else by_id.get(c.resolves_to or "")
            return (full.lookup_key or "") if full is not None else ""

        for _, owner, cluster in pipeline._quote_targets(res):
            if cluster is not None:
                cids.add(int(cluster.get("id") or 0))
            elif key_of(owner) in new_keys:
                unknown.add(key_of(owner))
        claims = extract_claims(doc.text, doc.citations)
        for c in doc.citations:
            k = claims.get(c.id)
            if k is None:
                continue
            claims_n += 1
            cluster = res.clusters.get(c.id)
            if k.skip:
                continue
            if cluster is None and key_of(c) not in new_keys:
                no_case[unresolved_reason([o.signal for o in res.own(c.id)])] += 1
            c4_n += 1
            if cluster is not None:
                if any(o.signal == "name_mismatch" for o in res.outcomes.get(c.id, [])):
                    continue
                cids.add(int(cluster.get("id") or 0))
                groq_max += 1
            elif key_of(c) in new_keys:
                unknown.add(key_of(c))
                groq_max += 1
    have = await cache.get_opinions(sorted(cids))
    opinion_new = len(cids - have.keys())
    lookup_requests = math.ceil(len(new_keys) / batch) if new_keys else 0
    return {
        "case_cites_with_claims": claims_n,
        "c4_claims": c4_n,
        "lookup_keys": len(keys),
        "lookup_keys_cached": len(cached),
        "lookup_keys_new": len(new_keys),
        "lookup_requests": lookup_requests,
        "cases_to_read": len(cids) + len(unknown),
        "opinions_cached": len(cids) - opinion_new,
        "opinion_requests_known": opinion_new,
        "opinion_requests_for_unlooked_cites_max": len(unknown),
        "requests_needed": lookup_requests + opinion_new + len(unknown),
        "groq_calls_max": groq_max,
        "no_case_from_cache": dict(no_case.most_common()),
    }


def usage_room(usage: dict, needed: int, config: LimitConfig) -> tuple[bool, list[str]]:
    """Does the "user" quota cover `needed` requests (day) and the first hour's share?"""
    rows = {
        r.get("window_seconds"): r
        for r in usage.get("current_usage", [])
        if r.get("scope") == "user"
    }
    lines, ok = [], True
    for window, name, want in (
        (3600, "hour", min(needed, config.per_hour)),
        (86400, "day", needed),
    ):
        row = rows.get(window)
        if row is None:
            lines.append(f"user/{name}: not reported by the API Usage endpoint")
            ok = False
            continue
        rem = int(row.get("remaining") or 0)
        good = rem >= want and not row.get("blocked")
        ok = ok and good
        lines.append(
            f"user/{name}: used {row.get('used')}/{row.get('limit')}, remaining {rem}, "
            f"need {want} -> {'OK' if good else 'NOT ENOUGH'}"
            f" (reset_at {row.get('reset_at') or '-'})"
        )
    return ok, lines


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    os.environ["GEMINI_FALLBACK"] = "false"  # not approved, and untested
    os.environ["GEMINI_API_KEY"] = ""
    # eyecite's "Unknown overlap case" warning is harmless; keep it out of the report output.
    logging.getLogger("eyecite.helpers").setLevel(logging.ERROR)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not args.offline and (not token or not os.environ.get("GROQ_API_KEY", "").strip()):
        print("COURTLISTENER_TOKEN and GROQ_API_KEY must be set.", file=sys.stderr)
        return 1
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    lines = DATA.read_text(encoding="utf-8").splitlines()
    row_ids = [("misattributed", i) for i in plan["misattributed_rows"]] + [
        ("clean", i) for i in plan["clean_rows"]
    ]
    rows = [json.loads(lines[i]) for _, i in row_ids]
    documents = [[Paragraph(id="p1", text=prep_text(r["text"]))] for r in rows]

    config = LimitConfig.from_env()
    budget = CappedBudget(config, args.max_requests, max_wait_s=3700.0)
    cache = open_cache()
    try:
        pre = await plan_run(documents, cache, budget.max_citations_per_request)
    finally:
        await cache.close()
    print("Preflight (from the local cache, no network):")
    print(json.dumps(pre, indent=1))
    needed = pre["requests_needed"]
    if needed > args.max_requests or pre["groq_calls_max"] > args.max_llm:
        print(
            f"Note: needs up to {needed} requests / {pre['groq_calls_max']} Groq calls; caps are "
            f"{args.max_requests} / {args.max_llm}. Past a cap, checks read 'limit reached'."
        )
    if args.offline:
        print("--offline: usage not checked.")
        return 0
    usage = fetch_usage(token)
    room, lines = usage_room(usage, min(needed, args.max_requests), config)
    print("CourtListener 'user' quota (API Usage endpoint):")
    for line in lines:
        print("  " + line)
    print(
        "Groq: requests left today come only with a completion response; the run checks them "
        "on every judge call."
    )
    if args.dry_run:
        print("--dry-run: nothing started.")
        return 0
    if not room:
        print("Refusing to start: not enough CourtListener quota (see above).", file=sys.stderr)
        return 2
    budget.sync_from_usage(usage.get("current_usage", []))
    user_rows = [r for r in usage.get("current_usage", []) if r.get("scope") == "user"]
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    cl = CourtListener(token, budget, base_url=base_url)
    cache = open_cache()
    used: dict[str, Any] = {"calls": 0}
    answers = load_answers()
    started = datetime.now(UTC)
    try:
        runs = await run_checks(
            documents,
            cl=cl,
            cache=cache,
            max_opinion_fetches=10_000,
            nli=nli,
            llm_complete=capped_complete(args.max_llm, pre["groq_calls_max"], used, answers),
        )
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()

    records: list[dict] = []
    flags: list[tuple[dict, str]] = []
    no_case: dict[str, Counter] = {"clean": Counter(), "misattributed": Counter()}
    raw = judge_answers(answers, used.get("keys", []))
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
            c1 = ""
            if f is None and res.resolved is None and not k.skip:
                c1 = unresolved_reason(run.signals.get(c.id, []))
                if label in no_case:
                    no_case[label][c1] += 1
            rec = {
                "sample": sample,
                "line": line_no,
                "cite": c.matched_text,
                "label": label,
                "signal": k.signal,
                "strong": k.strong,
                "outcome": outcome_of(f, why),
                "no_case_reason": c1,
                "stage": f.stage if f else "",
                "judge_label": p.label if p else "",
                "key_terms": [t.model_dump() for t in p.key_terms] if p else [],
                "evidence_verified": bool(f and f.evidence and f.evidence.verified),
                "verdict": res.verdict,
                "judge": raw.get(judge_header(k.text, judged_citation(res, c)), {}),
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
    # A row can cite the misattributed case more than once (e.g. line 890 cites Spencer v.
    # Maloney in full twice); each occurrence is a record. A row counts as caught if any of its
    # misattributed occurrences is flagged.
    mis_rows: dict[int, list[str]] = {}
    for r in records:
        if r["label"] == "misattributed":
            mis_rows.setdefault(r["line"], []).append(r["outcome"])
    rows_caught = sum(1 for o in mis_rows.values() if {"problem", "warning"} & set(o))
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
            "note": "requests actually sent this run; cached lookups/opinions cost nothing",
        },
        "preflight": pre,
        "usage_at_start": user_rows,
        "llm": {
            "groq_calls": used["calls"],
            "cap": args.max_llm,
            "failures": dict(failures),
            "downgrades": dict(downgrades),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "groq_rate_headers_last": used.get("headers", {}),
            "groq_stopped": used.get("stopped", ""),
        },
        "stages": dict(stages),
        "misattributed": tally("misattributed"),
        "misattributed_rows_caught": f"{rows_caught}/{len(mis_rows)}",
        "clean": tally("clean"),
        "no_case_reasons": {k: dict(v.most_common()) for k, v in no_case.items()},
        "clean_key_term_rule_fired": sum(
            1 for r in clean if r["outcome"] == "problem" and r["judge_label"] == "not_addressed"
        ),
        "records": records,
    }
    REPORT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps({k: v for k, v in report.items() if k != "records"}, indent=1))
    print("\nNo case to check (C1 coverage, not C4), by reason:")
    for label, counts in no_case.items():
        for reason, n in counts.most_common():
            print(f"  {label}: {n}  {reason}")
    print("\nMisattributed claims:")
    for r in records:
        if r["label"] == "misattributed":
            terms = ", ".join(f"{t['term']} ({t['hits']})" for t in r["key_terms"])
            why = f" ({r['no_case_reason']})" if r["no_case_reason"] else ""
            print(
                f"  line {r['line']} {r['cite']}: {r['outcome']}{why} [{r['stage']}] terms: {terms}"
            )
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
    ap.add_argument("--dry-run", action="store_true", help="print the plan and usage; no run")
    ap.add_argument(
        "--offline", action="store_true", help="cache only; no CourtListener/Groq calls"
    )
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
