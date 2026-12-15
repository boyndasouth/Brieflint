"""Plan (offline, no API calls) the M4 item-10 C4 sample on LePhantomCite aux_train (DECISIONS D3:
aux_train is for tuning/diagnostics, never headline numbers).

Sample = N rows with a `content_misrepresentation` cite that C4 CAN check (the cite, or the full
cite it refers to, is in the excerpt, and C4 would extract a claim for it) + M rows with no
labels, each drawn with a fixed seed. Every other unlabelled case cite in those rows is a clean
cite too. Cites with any other label (misquote, wrong pincite, ...) count as neither.

Cost (upper bounds, from the local cache that M1-M3 filled):
  - Citation Lookup requests: ceil(uncached unique full cites / 60);
  - opinion requests: one per distinct case with a C4 claim whose opinions aren't cached (an
    uncached lookup is assumed to resolve to one case);
  - LLM calls: one per C4 claim (NLI decides some first, so fewer in practice); tokens: the mean
    prompt and completion tokens of the recorded Groq calls in backend/tests/recorded/llm/.
Rows are dropped (last drawn first) until the totals fit --max-requests and --max-llm.

    uv run --project backend python eval/m4_c4_sample_plan.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from brieflint.cache import Cache, open_cache
from brieflint.claims import extract_claims
from brieflint.existence import local_check
from brieflint.extract import extract_document
from brieflint.models import Paragraph
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "eval" / "data" / "lephantomcite" / "aux_train.jsonl"
PLAN = ROOT / "eval" / "reports" / "m4_c4_sample_plan.json"
RECORDED = ROOT / "backend" / "tests" / "recorded" / "llm"
SEED_MIS = 20261217
SEED_CLEAN = 20261218
LOOKUP_BATCH = 60
MISATTR = "content_misrepresentation"


def labels_of(r: dict) -> dict[str, list[str]]:
    return {core(k): v for k, v in (r.get("list_hallucination_types") or {}).items()}


def analyse(r: dict) -> dict:
    """C4 claims in this row: which are the misattributed cite, which are clean, and why a
    misattributed cite can't be checked."""
    doc = extract_document([Paragraph(id="p1", text=prep_text(r["text"]))])
    by_id = {c.id: c for c in doc.citations}
    labelled = labels_of(r)
    claims = extract_claims(doc.text, doc.citations)
    out = {
        "mis_claims": 0,
        "clean_claims": 0,
        "reasons": Counter(),
        "cases": set(),
        "lookup_keys": set(),
        "skips": Counter(),
    }
    for c in doc.citations:
        if c.kind == "full" and c.lookup_key and local_check(c) is None:
            out["lookup_keys"].add(c.lookup_key)
    seen_mis: set[str] = set()
    for c in doc.citations:
        types = labelled.get(core(c.matched_text), [])
        is_mis = MISATTR in types
        if types and not is_mis:
            continue  # another label: neither clean nor misattributed
        k = claims.get(c.id)
        full = c if c.kind == "full" else by_id.get(c.resolves_to or "")
        if is_mis:
            seen_mis.add(core(c.matched_text))
        if k is None:
            if is_mis:
                out["reasons"]["not a case cite"] += 1
            continue
        if full is None or full.kind != "full" or not full.lookup_key:
            if is_mis:
                out["reasons"]["full cite cut from the excerpt"] += 1
            continue
        if local_check(full) is not None:
            if is_mis:
                out["reasons"]["unverifiable reporter"] += 1
            continue
        if k.skip:
            out["skips"][k.skip] += 1
            if is_mis:
                out["reasons"][f"no C4 ({k.skip})"] += 1
            continue
        if is_mis:
            out["reasons"]["checkable"] += 1
            out["mis_claims"] += 1
        else:
            out["clean_claims"] += 1
        out["cases"].add(full.lookup_key)
    for k in labelled:
        if MISATTR in labelled[k] and k not in seen_mis:
            out["reasons"]["labelled cite not extracted"] += 1
    return out


async def estimate(cache: Cache, keys: set[str], cases: set[str]) -> dict:
    cached = await cache.get_lookups(sorted(keys | cases))
    uncached = keys - cached.keys()
    opinion_max = 0
    for key in cases:
        hit = cached.get(key)
        if hit is None:
            opinion_max += 1
            continue
        if hit.status != 200 or len(hit.clusters) != 1:
            continue  # not found / ambiguous: no C4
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


def recorded_tokens() -> dict:
    ins, outs = [], []
    for p in RECORDED.glob("*.json"):
        for e in json.loads(p.read_text(encoding="utf-8"))["exchanges"]:
            u = e["response"].get("usage") or {}
            if u.get("prompt_tokens") is not None:
                ins.append(u["prompt_tokens"])
                outs.append(u.get("completion_tokens") or 0)
    n = len(ins)
    return {
        "calls": n,
        "prompt_mean": round(sum(ins) / n) if n else None,
        "prompt_max": max(ins) if n else None,
        "completion_mean": round(sum(outs) / n) if n else None,
        "completion_max": max(outs) if n else None,
    }


async def main_async(args: argparse.Namespace) -> int:
    load_dotenv(ROOT / ".env", override=False)
    load_dotenv(ROOT / "backend" / ".env", override=False)
    lines = DATA.read_text(encoding="utf-8").splitlines()
    rows = {i: json.loads(line) for i, line in enumerate(lines) if line.strip()}
    mis_ids = [
        i for i, r in rows.items() if any(MISATTR in v for v in labels_of(r).values())
    ]
    clean_ids = [i for i, r in rows.items() if not labels_of(r)]
    info = {i: analyse(rows[i]) for i in mis_ids}
    reasons: Counter = Counter()
    for a in info.values():
        reasons += a["reasons"]
    checkable = [i for i in mis_ids if info[i]["mis_claims"]]
    random.Random(SEED_MIS).shuffle(checkable)
    clean_pool = list(clean_ids)
    random.Random(SEED_CLEAN).shuffle(clean_pool)
    picked_clean: list[int] = []
    for i in clean_pool:  # clean rows with at least one C4 claim
        if len(picked_clean) >= args.clean_rows:
            break
        info[i] = analyse(rows[i])
        if info[i]["clean_claims"]:
            picked_clean.append(i)

    tok = recorded_tokens()
    n = min(args.mis_rows, len(checkable))
    cache = open_cache()
    try:
        while True:
            picked_mis = checkable[:n]
            keys: set[str] = set()
            cases: set[str] = set()
            for i in picked_mis + picked_clean:
                keys |= info[i]["lookup_keys"]
                cases |= info[i]["cases"]
            cost = await estimate(cache, keys, cases)
            claims = sum(
                info[i]["mis_claims"] + info[i]["clean_claims"] for i in picked_mis
            )
            claims += sum(info[i]["clean_claims"] for i in picked_clean)
            if (
                cost["total_requests_max"] <= args.max_requests
                and claims <= args.max_llm
            ) or n == 0:
                break
            n -= 1
    finally:
        await cache.close()

    llm_calls_max = claims
    plan = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": "aux_train.jsonl",
        "seed_misattributed": SEED_MIS,
        "seed_clean": SEED_CLEAN,
        "limits": {"max_requests": args.max_requests, "max_llm": args.max_llm},
        "aux_train_misattributed": {
            "rows": len(mis_ids),
            "cite_reasons": dict(reasons.most_common()),
            "checkable_rows": len(checkable),
        },
        "misattributed_rows": picked_mis,
        "clean_rows": picked_clean,
        "misattributed_claims": sum(info[i]["mis_claims"] for i in picked_mis),
        "clean_claims": sum(info[i]["clean_claims"] for i in picked_mis + picked_clean),
        "courtlistener": cost,
        "llm": {
            "calls_max": llm_calls_max,
            "recorded_token_basis": tok,
            "prompt_tokens_max_est": llm_calls_max * (tok["prompt_mean"] or 0),
            "completion_tokens_max_est": llm_calls_max * (tok["completion_mean"] or 0),
        },
    }
    PLAN.write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8")
    print(
        json.dumps({k: v for k, v in plan.items() if not k.endswith("_rows")}, indent=1)
    )
    print(
        f"misattributed rows: {len(picked_mis)}  clean rows: {len(picked_clean)}  -> {PLAN}"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mis-rows", type=int, default=20)
    ap.add_argument("--clean-rows", type=int, default=10)
    ap.add_argument("--max-requests", type=int, default=60)
    ap.add_argument("--max-llm", type=int, default=90, help="Groq: 100 requests/day")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
