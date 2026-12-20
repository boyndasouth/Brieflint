"""Run Brieflint on LePhantomCite (SPEC §9, DECISIONS D29-D32).

Subcommands:
  select    Offline. Writes the tuning row list (aux_train rows fully in the cache) and the
            stratified held-out row list with its seeded run order (D30).
  tune      Offline by default: the full pipeline on the tuning rows from the cache, real NLI,
            judge answers from the answer store. --max-llm N allows N live Groq calls for
            prompts not in the store. Writes eval/data/m5/tune_records.jsonl.
  prefetch  Held-out lookups and opinions into the cache, before the freeze. Prints request
            counts only: no verdicts, no coverage, nothing joined to labels (D30).
  run       The held-out run: resumable, pinned (D29 item 4), daily caps, row-atomic (D30).
  drip      The same run, paced by the quota: each row downloads when the CourtListener
            quota covers it (day reserve, hour limit), then is judged, in seeded order.
  collect   Offline: copy the held-out records, ablation records and run summary into
            eval/reports/ (no text), for report.py.
  replay    Offline: rebuild held-out records from the cache and stored answers, plus the
            privacy-mode (NLI-only) records for ablation level 4 (D31).

    uv run --project backend --extra nli python eval/run_benchmark.py select
    uv run --project backend --extra nli python eval/run_benchmark.py tune
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from brieflint import llm
from brieflint.cache import open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import extract_document
from brieflint.nli import get_nli
from brieflint.pipeline import run_checks
from brieflint.ratelimit import Budget, LimitConfig

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "scripts"))
import m5_common as m5
from m3_c3_sample_run import CappedBudget
from m4_c4_sample_run import plan_run, usage_room

TUNE_RECORDS = m5.WORK / "tune_records.jsonl"
RUN_DIR = m5.WORK / "heldout"
RUN_ROWS = RUN_DIR / "rows.jsonl"
RUN_DISCARDS = RUN_DIR / "discards.jsonl"
RUN_PRIVACY = RUN_DIR / "privacy_rows.jsonl"
PREFETCH_LOG = m5.REPORTS / "m5_prefetch.json"
LOOKUP_BATCH = 60


def setup_env() -> None:
    load_dotenv(m5.ROOT / ".env", override=False)
    load_dotenv(m5.ROOT / "backend" / ".env", override=False)
    os.environ["GEMINI_FALLBACK"] = "false"  # not approved for eval runs (D25)
    os.environ["GEMINI_API_KEY"] = ""
    # D33: load the NLI model only from the local cache, at the pinned revision (no Hub check).
    os.environ["HF_HUB_OFFLINE"] = "1"
    logging.getLogger("eyecite.helpers").setLevel(logging.ERROR)


def judge_model() -> str:
    return dict(llm.providers()).get("groq", llm.DEFAULT_GROQ_MODEL)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def append_jsonl(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(item, ensure_ascii=False) + "\n")


# --- select ----------------------------------------------------------------------------------


async def cmd_select(_: argparse.Namespace) -> int:
    ev = m5.load_rows("eval")
    order, picked = m5.select_heldout(ev)
    labelled: Counter = Counter()
    for i in order:
        for v in m5.row_types(ev[i]).values():
            labelled.update(x for x in v if x in m5.CATEGORIES or x == m5.OPTIONAL)
    write_json(
        m5.HELDOUT_ROWS,
        {
            "split": "eval",
            "seed": m5.SEED,
            "allocation": m5.HELDOUT_ALLOC,
            "stratum_sizes": dict(Counter(m5.stratum(r) for r in ev)),
            "rows_by_stratum": picked,
            "order": order,
            "labelled_cites": dict(sorted(labelled.items())),
        },
    )
    aux = m5.load_rows("aux_train")
    cache = open_cache()
    try:
        free = []
        for i, d in enumerate(m5.documents(aux)):
            p = await plan_run([d], cache, LOOKUP_BATCH)
            if p["requests_needed"] == 0:
                free.append(i)
    finally:
        await cache.close()
    write_json(
        m5.TUNING_ROWS,
        {
            "split": "aux_train",
            "rule": "rows whose lookups and opinions are all in the cache (0 requests), D29",
            "rows": free,
            "rows_by_stratum": dict(Counter(m5.stratum(aux[i]) for i in free)),
        },
    )
    print(f"held-out: {len(order)} rows -> {m5.HELDOUT_ROWS}")
    print(f"tuning: {len(free)} rows -> {m5.TUNING_ROWS}")
    return 0


# --- tune ------------------------------------------------------------------------------------


async def cmd_tune(args: argparse.Namespace) -> int:
    rows_all = m5.load_rows("aux_train")
    ids = json.loads(m5.TUNING_ROWS.read_text(encoding="utf-8"))["rows"]
    rows = [rows_all[i] for i in ids]
    docs = m5.documents(rows)
    if not os.environ.get("GROQ_API_KEY", "").strip():
        if args.max_llm:
            print("GROQ_API_KEY must be set for --max-llm > 0.", file=sys.stderr)
            return 1
        os.environ["GROQ_API_KEY"] = "replay-only"  # providers() needs a key; no call is made
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    model = judge_model()
    allow = None
    if args.live_cites:
        from brieflint.claims import extract_claims

        wanted: list[str] = []
        for sel in args.live_cites:
            line, _, cite = sel.partition(":")
            doc = extract_document(m5.documents([rows_all[int(line)]])[0])
            ks = extract_claims(doc.text, doc.citations)
            wanted += [
                ks[c.id].text
                for c in doc.citations
                if c.matched_text == cite and ks.get(c.id) and ks[c.id].text
            ]
        print(f"live judge calls allowed for {len(wanted)} claims of {len(args.live_cites)} cites")

        def allow(user: str, wanted: list[str] = wanted) -> bool:
            return any(f"Statement: {w}\n" in user for w in wanted)

    judge = m5.Judge(
        m5.AnswerStore(),
        model=model,
        live=args.max_llm > 0,
        cap=args.max_llm,
        reserve=5,
        allow=allow,
    )
    cache = open_cache()
    t0 = time.perf_counter()
    try:
        runs = await run_checks(
            docs, cl=None, cache=cache, max_opinion_fetches=10_000, nli=nli, llm_complete=judge
        )
        memo: dict[int, str] = {}
        out: list[dict] = []
        missed: list[dict] = []
        for line, row, d, run in zip(ids, rows, docs, runs, strict=True):
            recs, miss = await m5.build_records(line, row, extract_document(d), run, cache, memo)
            out += recs
            missed += miss
    finally:
        await cache.close()
    TUNE_RECORDS.parent.mkdir(parents=True, exist_ok=True)
    with TUNE_RECORDS.open("w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "meta": {
                        "rows": len(ids),
                        "rules_tree": m5.git("rev-parse", "HEAD:backend/src/brieflint"),
                        "dirty": bool(m5.git("status", "--porcelain", "--", "backend/src")),
                        **m5.judge_pins(model),
                        "judge_replayed": judge.replayed,
                        "judge_missing": judge.missing,
                        "judge_live": judge.calls,
                        "groq_rate_headers": judge.headers,
                        "seconds": round(time.perf_counter() - t0, 1),
                    },
                    "not_extracted": missed,
                }
            )
            + "\n"
        )
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(
        f"tune: {len(ids)} rows, {len(out)} citations; judge answers replayed {judge.replayed}, "
        f"missing {judge.missing}, live {judge.calls} -> {TUNE_RECORDS}"
    )
    return 0


# --- held-out: prefetch, run, replay ---------------------------------------------------------


def heldout() -> tuple[list[int], list[dict]]:
    plan = json.loads(m5.HELDOUT_ROWS.read_text(encoding="utf-8"))
    rows = m5.load_rows("eval")
    return plan["order"], rows


def preflight_usage(token: str, needed: int, config: LimitConfig) -> tuple[bool, dict]:
    sys.path.insert(0, str(m5.ROOT / "backend" / "scripts"))
    from cl_usage import fetch_usage

    usage = fetch_usage(token)
    ok, lines = usage_room(usage, needed, config)
    for line in lines:
        print("  " + line)
    return ok, usage


class TimedBudget(CappedBudget):
    """The capped limiter, timing the waits (excluded from latency, D32 item 8)."""

    def __init__(self, config: LimitConfig, cap: int, **kw: float) -> None:
        super().__init__(config, cap, **kw)
        self.wait_s = 0.0

    async def acquire_lookup(self, citations: int) -> Any:
        t = time.perf_counter()
        try:
            return await super().acquire_lookup(citations)
        finally:
            self.wait_s += time.perf_counter() - t

    async def acquire_request(self) -> Any:
        t = time.perf_counter()
        try:
            return await super().acquire_request()
        finally:
            self.wait_s += time.perf_counter() - t


def client(token: str, budget: Budget) -> CourtListener:
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    return CourtListener(token, budget, base_url=base_url)


async def cmd_prefetch(args: argparse.Namespace) -> int:
    """Lookups and opinions for the held-out rows into the cache. Counts only (D30)."""
    order, rows = heldout()
    docs = m5.documents([rows[i] for i in order])
    cache = open_cache()
    try:
        pre = await plan_run(docs, cache, LOOKUP_BATCH)
    finally:
        await cache.close()
    print(
        f"Preflight: {pre['requests_needed']} requests at most "
        f"({pre['lookup_requests']} lookup, {pre['opinion_requests_known']} known opinions, "
        f"<= {pre['opinion_requests_for_unlooked_cites_max']} for cites not looked up yet)"
    )
    if args.offline:
        return 0
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN must be set.", file=sys.stderr)
        return 1
    config = LimitConfig.from_env()
    ok, usage = preflight_usage(token, min(pre["requests_needed"], args.max_requests), config)
    if args.dry_run:
        return 0
    if not ok:
        print("Refusing to start: not enough CourtListener quota.", file=sys.stderr)
        return 2
    budget = TimedBudget(config, args.max_requests, max_wait_s=3700.0)
    budget.sync_from_usage(usage.get("current_usage", []))
    cl = client(token, budget)
    cache = open_cache()
    try:
        # Existence first (batched lookups), then C3/C4 fetch the opinions. No NLI, no LLM:
        # privacy mode with no NLI makes C4 skip, so opinions for C4 come from the fast pass
        # only for quoted cases; the rest are fetched by a C4 pass with a stub that decides
        # nothing (results discarded, never printed).
        await run_checks(docs, cl=cl, cache=cache, depth="existence", max_opinion_fetches=0)
        runs = await run_checks(
            docs,
            cl=cl,
            cache=cache,
            depth="full",
            max_opinion_fetches=10_000,
            privacy_mode=True,
            nli=_NoDecisionNLI(),
        )
        opinion_requests = sum(r.opinion_requests for r in runs)
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()
    log = json.loads(PREFETCH_LOG.read_text(encoding="utf-8")) if PREFETCH_LOG.exists() else []
    log.append(
        {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "requests": cl.requests_made,
            "throttled_429": cl.throttled,
            "opinion_requests": opinion_requests,
            "cap": args.max_requests,
            "cap_reached": budget.used >= args.max_requests,
        }
    )
    write_json(PREFETCH_LOG, log)
    print(f"prefetch: {cl.requests_made} requests ({opinion_requests} opinions), counts only")
    return 0


class _NoDecisionNLI:
    """Makes C4 load each case's opinions without deciding anything (prefetch only)."""

    def scores(self, claim: str, passages: list[str]) -> list[Any]:
        from brieflint.nli import NLIScore

        return [NLIScore(entailment=0.0, neutral=1.0, contradiction=0.0) for _ in passages]


def frozen_pins() -> dict:
    if not m5.FROZEN.exists():
        raise SystemExit("No eval/reports/m5_frozen.json: the rules aren't frozen yet (D29).")
    return json.loads(m5.FROZEN.read_text(encoding="utf-8"))


def check_pins(frozen: dict, model: str) -> dict:
    now = {"rules_tree": m5.rules_tree(), **m5.judge_pins(model), **m5.env_pins()}
    diff = {k: (frozen.get(k), v) for k, v in now.items() if frozen.get(k) != v}
    if diff:
        raise SystemExit(f"Refusing: pinned values differ from the freeze (D29 item 4): {diff}")
    return now


async def write_row(
    line: int,
    row: dict,
    d: Any,
    run: Any,
    cache: Any,
    memo: dict[int, str],
    pins: dict,
    status: str,
    seconds: float,
    requests: int,
) -> None:
    recs, missed = await m5.build_records(line, row, extract_document(d), run, cache, memo)
    append_jsonl(
        RUN_ROWS,
        {
            "line": line,
            "pins": pins,
            "status": status,
            "seconds": round(seconds, 3),
            "requests": requests,
            "cases_loaded": run.opinion_requests + run.opinion_cache_hits,
            "stages": run.stages,
            "llm_calls": run.llm_calls,
            "llm_failures": run.llm_failures,
            "llm_downgrades": run.llm_downgrades,
            "tokens_in": run.llm_tokens_in,
            "tokens_out": run.llm_tokens_out,
            "records": recs,
            "not_extracted": missed,
        },
    )


def cl_room(token: str, reserve: int) -> tuple[int, dict, str]:
    """Requests that may be spent now: day remaining minus the reserve, capped by the hour."""
    from cl_usage import fetch_usage

    usage = fetch_usage(token)
    rows = {
        r.get("window_seconds"): r
        for r in usage.get("current_usage", [])
        if r.get("scope") == "user"
    }
    day, hour = rows.get(86400) or {}, rows.get(3600) or {}
    if not day or not hour or day.get("blocked") or hour.get("blocked"):
        return 0, usage, "usage not reported or blocked"
    room = min(int(day.get("remaining") or 0) - reserve, int(hour.get("remaining") or 0))
    note = f"day {day.get('used')}/{day.get('limit')}, hour {hour.get('used')}/{hour.get('limit')}"
    return max(0, room), usage, note


def stamp() -> str:
    return time.strftime("%H:%M:%SZ", time.gmtime())


# CourtListener connection failures: the row didn't finish cleanly (D30 item 3).
CL_FAILURES = {"lookup_error", "quote_fetch_error", "prop_fetch_error"}
TRANSIENT = {"provider_error", "cl_error"}


def resync(budget: Budget, usage: dict) -> None:
    """Make the limiter's windows match CourtListener's count now.

    `Budget.sync_from_usage` only adds: it records the server's usage as one lump stamped
    now, and the lump stays for the whole window even after the server's rolling count has
    dropped. In a run lasting hours the day window then fills up locally and refuses
    requests the server would allow. Clearing the windows first makes the server's view the
    only one (blocks from a 429 are kept).
    """
    for w in (*budget.user.values(), budget.citations):
        w._events.clear()
    budget.sync_from_usage(usage.get("current_usage", []))


def is_cache_drop(exc: ValueError) -> bool:
    """libsql reports lost Turso connections as ValueError with these prefixes."""
    return str(exc).startswith(("Hrana:", "sync error:"))


async def reopen_cache(cache: Any, poll_minutes: float) -> Any:
    with contextlib.suppress(ValueError):  # the connection is already gone
        await cache.close()
    while True:
        try:
            return open_cache()
        except ValueError as exc:
            if not is_cache_drop(exc):
                raise
            print(f"{stamp()} cache unreachable; wait")
            await asyncio.sleep(poll_minutes * 60)


async def cmd_drip(args: argparse.Namespace) -> int:
    """One process, seeded order: download a row when the quota covers it, then judge it.

    Before each row, the offline plan gives that row's worst-case CourtListener need. The
    row runs only when the user quota covers it (day remaining minus --reserve, and the hour
    remaining); otherwise the loop waits --poll-minutes and asks again. Downloads and judging
    happen in this process only, so the cache has one writer. Once the Groq cap is reached
    the loop keeps downloading in seeded order (privacy-mode pass, results thrown away) and
    stops judging; the row that hit the cap is discarded and retried first next time.

    A dropped cache connection or a CourtListener connection failure discards the row in
    progress and retries it (D30 item 3: a row is written only when it finished cleanly).
    """
    frozen = frozen_pins()
    model = judge_model()
    pins = check_pins(frozen, model)
    order, rows = heldout()
    done = {r["line"] for r in read_jsonl(RUN_ROWS)}
    discards = read_jsonl(RUN_DISCARDS)
    pending = [i for i in order if i not in done]
    deadline = time.time() + args.hours * 3600
    print(f"{stamp()} held-out: {len(done)}/{len(order)} rows done, {len(discards)} discards")
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token or not os.environ.get("GROQ_API_KEY", "").strip():
        print("COURTLISTENER_TOKEN and GROQ_API_KEY must be set.", file=sys.stderr)
        return 1
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    config = LimitConfig.from_env()
    budget = TimedBudget(config, 0, max_wait_s=3700.0)
    cl = client(token, budget)
    judge = m5.Judge(
        m5.AnswerStore(),
        model=model,
        live=True,
        cap=args.max_llm,
        spacing_s=args.groq_spacing,
        reserve=args.groq_reserve,
    )
    cache = open_cache()
    memo: dict[int, str] = {}
    bump: dict[int, int] = {}
    stop, judging, rows_done, rows_downloaded = "", True, 0, 0
    session_discards = 0
    retrying: set[int] = set()
    drops: Counter[int] = Counter()

    def discard(line: int, reason: str) -> int:
        """Record the discard; return how many transient (non-budget) ones the row has had."""
        nonlocal session_discards
        tries = 1 + sum(1 for x in discards if x["line"] == line)
        append_jsonl(RUN_DISCARDS, {"line": line, "reason": reason, "try": tries})
        discards.append({"line": line, "reason": reason})
        session_discards += 1
        return sum(1 for x in discards if x["line"] == line and x["reason"] in TRANSIENT)

    i = 0
    try:
        while i < len(pending) and time.time() < deadline:
            started = False
            try:
                line = pending[i]
                d = m5.documents([rows[line]])[0]
                need = (await plan_run([d], cache, LOOKUP_BATCH))["requests_needed"]
                need += bump.get(line, 0)
                if not judging and need == 0:
                    i += 1
                    continue
                if need > 0 or line in retrying:  # a retry first proves the network is back
                    try:
                        room, usage, note = cl_room(token, args.reserve)
                    except Exception as exc:  # usage endpoint hiccup: wait, ask again
                        room, usage, note = 0, {}, f"usage check failed: {type(exc).__name__}"
                    if room < need or not usage:
                        print(f"{stamp()} row {i + 1}: needs <= {need}, room {room} ({note}); wait")
                        await asyncio.sleep(args.poll_minutes * 60)
                        continue
                    resync(budget, usage)
                    budget.cap = budget.used + room
                if not judging:
                    # Download only: privacy mode, a stub NLI; nothing is decided or kept.
                    await run_checks(
                        [d],
                        cl=cl,
                        cache=cache,
                        depth="full",
                        max_opinion_fetches=10_000,
                        privacy_mode=True,
                        nli=_NoDecisionNLI(),
                    )
                    rows_downloaded += 1
                    left = (await plan_run([d], cache, LOOKUP_BATCH))["requests_needed"]
                    if not (0 < left < need):  # done, or nothing more this pass can fetch
                        i += 1
                    continue
                started = True
                ev0, w0, j0 = len(judge.events), budget.wait_s, judge.seconds
                req0 = cl.requests_made
                t = time.perf_counter()
                (run,) = await run_checks(
                    [d], cl=cl, cache=cache, max_opinion_fetches=10_000, nli=nli, llm_complete=judge
                )
                wall = time.perf_counter() - t
                status = m5.row_status(run, judge, ev0)
                if status == "ok" and any(
                    x in CL_FAILURES for v in run.signals.values() for x in v
                ):
                    status = "cl_error"
                if status != "ok":
                    transient = discard(line, status)
                    started = False
                    retrying.add(line)
                    groq_hit = "budget" in judge.events[ev0:]
                    if status == "retired":
                        stop = judge.retired
                        break
                    if status == "budget" and groq_hit:
                        print(f"{stamp()} row {i + 1}: Groq cap reached; downloads only from here")
                        judging = False
                        continue  # same row: its opinions are cached, the next try judges it
                    if status == "budget":
                        print(f"{stamp()} row {i + 1}: CourtListener room ran out; wait, retry row")
                        bump[line] = bump.get(line, 0) + 3  # the plan was short for this row
                        await asyncio.sleep(args.poll_minutes * 60)
                        continue
                    if transient < 3:
                        print(f"{stamp()} row {i + 1}: {status}; wait, retry row")
                        await asyncio.sleep(args.poll_minutes * 60)
                        continue
                    # A third transient failure: keep the row as the product shows it (D30 item 3).
                seconds = wall - (budget.wait_s - w0) - (judge.seconds - j0)
                await write_row(
                    line,
                    rows[line],
                    d,
                    run,
                    cache,
                    memo,
                    pins,
                    status,
                    seconds,
                    cl.requests_made - req0,
                )
                rows_done += 1
                i += 1
            except ValueError as exc:
                if not is_cache_drop(exc):
                    raise
                print(f"{stamp()} row {i + 1}: cache connection dropped; reopen, retry row")
                if started:
                    discard(pending[i], "cache_error")
                    retrying.add(pending[i])
                    drops[pending[i]] += 1
                    if drops[pending[i]] >= 5:  # not a blip; don't spend quota on a loop
                        raise
                cache = await reopen_cache(cache, args.poll_minutes)
    finally:
        print(f"{stamp()} " + cl.stats_line())
        await cl.aclose()
        try:
            await cache.close()
        except ValueError as exc:  # only the last sync failed; the rows are already on disk
            print(f"{stamp()} cache close: {type(exc).__name__}")
    total = len({r["line"] for r in read_jsonl(RUN_ROWS)})
    print(
        f"{stamp()} drip: {rows_done} rows judged, {session_discards} discarded, "
        f"{rows_downloaded} more rows downloaded only; CL {cl.requests_made} requests, "
        f"Groq {judge.calls} live calls ({judge.replayed} from the store); "
        f"{total}/{len(order)} rows done"
    )
    if stop:
        print("STOPPED: " + stop, file=sys.stderr)
        return 3
    return 0


async def cmd_run(args: argparse.Namespace) -> int:
    frozen = frozen_pins()
    model = judge_model()
    pins = check_pins(frozen, model)
    order, rows = heldout()
    done = {r["line"] for r in read_jsonl(RUN_ROWS)}
    discards = read_jsonl(RUN_DISCARDS)
    # D30 item 4: always resume at the first unfinished row of the seeded order.
    pending = [i for i in order if i not in done]
    print(f"held-out: {len(done)}/{len(order)} rows done, {len(discards)} discards so far")
    if not pending:
        return 0
    cache = open_cache()
    try:
        pre = await plan_run(m5.documents([rows[i] for i in pending]), cache, LOOKUP_BATCH)
    finally:
        await cache.close()
    print(f"Preflight: up to {pre['requests_needed']} requests, {pre['groq_calls_max']} Groq calls")
    if args.offline:
        return 0
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token or not os.environ.get("GROQ_API_KEY", "").strip():
        print("COURTLISTENER_TOKEN and GROQ_API_KEY must be set.", file=sys.stderr)
        return 1
    config = LimitConfig.from_env()
    ok, usage = preflight_usage(token, min(pre["requests_needed"], args.max_requests), config)
    if args.dry_run:
        return 0
    if args.max_requests == 0:
        print("--max-requests 0: cached rows only; stops at the first row that needs a request.")
    elif not ok and pre["requests_needed"] > 0:
        print("Refusing to start: not enough CourtListener quota.", file=sys.stderr)
        return 2
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    budget = TimedBudget(config, args.max_requests, max_wait_s=3700.0)
    budget.sync_from_usage(usage.get("current_usage", []))
    cl = client(token, budget)
    judge = m5.Judge(
        m5.AnswerStore(),
        model=model,
        live=True,
        cap=args.max_llm,
        spacing_s=args.groq_spacing,
        reserve=args.groq_reserve,
    )
    cache = open_cache()
    stop = ""
    memo: dict[int, str] = {}
    try:
        # Batched lookups for everything pending (one request per 60 unique misses).
        await run_checks(
            m5.documents([rows[i] for i in pending]),
            cl=cl,
            cache=cache,
            depth="existence",
            max_opinion_fetches=0,
        )
        for line in pending:
            ev0, w0, j0 = len(judge.events), budget.wait_s, judge.seconds
            req0 = cl.requests_made
            d = m5.documents([rows[line]])[0]
            t = time.perf_counter()
            (run,) = await run_checks(
                [d], cl=cl, cache=cache, max_opinion_fetches=10_000, nli=nli, llm_complete=judge
            )
            wall = time.perf_counter() - t
            status = m5.row_status(run, judge, ev0)
            if status != "ok":
                tries = 1 + sum(1 for x in discards if x["line"] == line)
                append_jsonl(RUN_DISCARDS, {"line": line, "reason": status, "try": tries})
                discards.append({"line": line, "reason": status})
                transient = status == "provider_error" and tries < 3
                if status == "retired":
                    stop = judge.retired
                elif status == "budget" or transient:
                    stop = f"row {line}: {status}; stopping for today (row will be retried)"
                if stop:
                    break
                # A third transient failure: keep the row as the product shows it (D30 item 3).
            seconds = wall - (budget.wait_s - w0) - (judge.seconds - j0)
            await write_row(
                line,
                rows[line],
                d,
                run,
                cache,
                memo,
                pins,
                status,
                seconds,
                cl.requests_made - req0,
            )
    finally:
        print(cl.stats_line())
        await cl.aclose()
        await cache.close()
    left = len(order) - len({r["line"] for r in read_jsonl(RUN_ROWS)})
    print(f"Groq: {judge.calls} live calls, {judge.replayed} from the store. {left} rows left.")
    if stop:
        print("STOPPED: " + stop, file=sys.stderr)
        return 3
    return 0


async def cmd_replay(args: argparse.Namespace) -> int:
    """Offline: privacy-mode (NLI only) records for ablation level 4 (D31)."""
    order, rows = heldout()
    done = [r["line"] for r in read_jsonl(RUN_ROWS)]
    done_set = set(done)
    lines = [i for i in order if i in done_set]
    nli = get_nli()
    if nli is None:
        print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
        return 1
    docs = m5.documents([rows[i] for i in lines])
    cache = open_cache()
    memo: dict[int, str] = {}
    try:
        runs = await run_checks(
            docs, cl=None, cache=cache, max_opinion_fetches=10_000, privacy_mode=True, nli=nli
        )
        RUN_PRIVACY.unlink(missing_ok=True)
        for line, d, run in zip(lines, docs, runs, strict=True):
            recs, _ = await m5.build_records(
                line, rows[line], extract_document(d), run, cache, memo
            )
            append_jsonl(RUN_PRIVACY, {"line": line, "records": recs})
    finally:
        await cache.close()
    print(f"replay: privacy-mode records for {len(lines)} rows -> {RUN_PRIVACY}")
    return 0


VERIFY_DIR = m5.WORK / "verify"


class _RecordedCL:
    """Stands in for CourtListener in `verify`: no network.

    The cache keeps only definite lookup answers (200/300/400/404), so a cite CourtListener
    couldn't read ("unparsed") is asked again on every run. In the held-out run every such
    miss came back "unparsed"; this answers misses that way. If any had been something else,
    the replayed record differs and `verify --part compare` reports it. Opinion fetches never
    happen offline (all cached); one would fail loudly.
    """

    def __init__(self) -> None:
        self.unparsed = 0
        self.fetches = 0

    async def lookup_citations(self, keys: list[str]) -> dict:
        from brieflint.courtlistener import LookupResult

        self.unparsed += len(keys)
        return {k: LookupResult(k, "unparsed") for k in keys}

    async def fetch_opinions(self, cluster_id: int) -> list:
        from brieflint.courtlistener import CourtListenerError

        self.fetches += 1
        raise CourtListenerError("verify is offline: opinion not in the cache")


async def cmd_verify(args: argparse.Namespace) -> int:
    """Offline: replay the held-out rows from the cache and stored judge answers, and check
    that every record, and the results table, come out identical to eval/reports (D37).

    --part full|privacy replays one mode into eval/data/m5/verify/ (the two can run side by
    side); --part compare checks the replays against the committed reports.
    """
    order, rows = heldout()
    committed = {r["line"]: r for r in read_jsonl(m5.REPORTS / "m5_heldout_records.jsonl")}
    lines = [i for i in order if i in committed]
    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    full_out, priv_out = VERIFY_DIR / "full_records.jsonl", VERIFY_DIR / "privacy.json"
    if args.part in ("full", "privacy"):
        frozen = frozen_pins()
        now = m5.rules_tree()
        print(f"rule code {now[:12]} (frozen {frozen['rules_tree'][:12]})")
        nli = get_nli()
        if nli is None:
            print("NLI model not available (uv sync --extra nli).", file=sys.stderr)
            return 1
        cache = open_cache()
        memo: dict[int, str] = {}
        try:
            if args.part == "full":
                judge = m5.Judge(m5.AnswerStore(), model=judge_model(), live=False)
                rec_cl = _RecordedCL()
                full_out.unlink(missing_ok=True)
                for line in lines:
                    d = m5.documents([rows[line]])[0]
                    (run,) = await run_checks(
                        [d],
                        cl=rec_cl,  # type: ignore[arg-type]
                        cache=cache,
                        max_opinion_fetches=10_000,
                        nli=nli,
                        llm_complete=judge,
                    )
                    recs, missed = await m5.build_records(
                        line, rows[line], extract_document(d), run, cache, memo
                    )
                    append_jsonl(
                        full_out,
                        {
                            "line": line,
                            "records": recs,
                            "not_extracted": missed,
                            "stages": run.stages,
                            "llm_downgrades": run.llm_downgrades,
                        },
                    )
                print(
                    f"full: {len(lines)} rows, {judge.missing} judge answers missing, "
                    f"{rec_cl.unparsed} uncached lookups answered 'unparsed', "
                    f"{rec_cl.fetches} opinion fetches attempted"
                )
            else:
                docs = m5.documents([rows[i] for i in lines])
                runs = await run_checks(
                    docs,
                    cl=None,
                    cache=cache,
                    max_opinion_fetches=10_000,
                    privacy_mode=True,
                    nli=nli,
                )
                privacy = {}
                for line, d, run in zip(lines, docs, runs, strict=True):
                    recs, _ = await m5.build_records(
                        line, rows[line], extract_document(d), run, cache, memo
                    )
                    privacy.update({f"{line}:{r['id']}": r["outcomes"] for r in recs})
                write_json(priv_out, dict(sorted(privacy.items())))
                print(f"privacy: {len(privacy)} records")
        finally:
            await cache.close()
        return 0
    # compare
    import report

    replay = {r["line"]: r for r in read_jsonl(full_out)}
    priv = json.loads(priv_out.read_text(encoding="utf-8"))
    priv_committed = json.loads((m5.REPORTS / "m5_heldout_privacy.json").read_text("utf-8"))
    diffs = []
    for line in lines:
        a, b = committed[line], replay.get(line, {})
        for key in ("records", "not_extracted", "stages", "llm_downgrades"):
            if json.loads(json.dumps(a[key], sort_keys=True)) != b.get(key):
                diffs.append(f"row {line}: {key}")
    pdiff = sorted(
        k for k in set(priv) | set(priv_committed) if priv.get(k) != priv_committed.get(k)
    )
    # Render the results table from the replayed records (run metadata kept) and compare.
    tmp = VERIFY_DIR / "records_replayed.jsonl"
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            row = {**committed[line], **{k: replay[line][k] for k in ("records", "not_extracted")}}
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    report.RECORDS, report.PRIVACY = tmp, priv_out
    same_table = report.render() == report.OUT.read_text(encoding="utf-8")
    print(
        f"verify: {len(lines)} rows; {len(diffs)} full-run differences, {len(pdiff)} privacy "
        f"differences; results table {'identical' if same_table else 'DIFFERENT'}"
    )
    for x in (diffs + pdiff)[:20]:
        print("  " + x)
    return 0 if not diffs and not pdiff and same_table else 1


async def cmd_freeze(_: argparse.Namespace) -> int:
    """Write eval/reports/m5_frozen.json from the committed rule code (D29 item 4, D33)."""
    if m5.FROZEN.exists():
        raise SystemExit("Already frozen: eval/reports/m5_frozen.json exists (D29 item 5).")
    pins = {"rules_tree": m5.rules_tree(), **m5.judge_pins(judge_model()), **m5.env_pins()}
    if not pins["nli_revision"]:
        raise SystemExit("NLI model not in the local cache: can't pin its revision.")
    write_json(
        m5.FROZEN,
        {
            "decision": "D33",
            **pins,
            "suspected_label_errors": [],
            "label_error_rule": "D33: wrong case at the cite (lookup), the brief's own quotation "
            "differs from a clean opinion passage, or the dataset's correction log; never a C4 "
            "flag or a Brieflint error. Secondary rate only.",
        },
    )
    print(json.dumps(pins, indent=1))
    return 0


def cmd_collect(_: argparse.Namespace) -> int:
    """Offline: copy the held-out records (no text) into eval/reports/ for report.py."""
    rows = read_jsonl(RUN_ROWS)
    order = json.loads(m5.HELDOUT_ROWS.read_text(encoding="utf-8"))["order"]
    rank = {line: i for i, line in enumerate(order)}
    rows.sort(key=lambda r: rank[r["line"]])
    with (m5.REPORTS / "m5_heldout_records.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    privacy = {
        f"{row['line']}:{r['id']}": r["outcomes"]
        for row in read_jsonl(RUN_PRIVACY)
        for r in row["records"]
    }
    write_json(m5.REPORTS / "m5_heldout_privacy.json", dict(sorted(privacy.items())))
    discards = read_jsonl(RUN_DISCARDS)
    write_json(
        m5.REPORTS / "m5_heldout_run.json",
        {
            "rows_done": len(rows),
            "rows_planned": len(order),
            "discards": len(discards),
            "rows_retried": len({d["line"] for d in discards}),
            "discards_by_reason": dict(sorted(Counter(d["reason"] for d in discards).items())),
            "kept_after_transient_failures": sum(1 for r in rows if r["status"] != "ok"),
        },
    )
    print(f"collect: {len(rows)} rows, {len(discards)} discards -> eval/reports/")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    t = sub.add_parser("tune")
    t.add_argument("--max-llm", type=int, default=0)
    t.add_argument("--live-cites", nargs="*", default=[], help='"line:cite" allowed to call Groq')
    p = sub.add_parser("prefetch")
    p.add_argument("--max-requests", type=int, default=110)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--offline", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--max-requests", type=int, default=110)
    r.add_argument("--max-llm", type=int, default=90)
    r.add_argument("--groq-spacing", type=float, default=20.0)
    r.add_argument("--groq-reserve", type=int, default=5)
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--offline", action="store_true")
    dr = sub.add_parser("drip")
    dr.add_argument("--reserve", type=int, default=10, help="CL day requests left untouched")
    dr.add_argument("--max-llm", type=int, default=90)
    dr.add_argument("--groq-spacing", type=float, default=20.0)
    dr.add_argument("--groq-reserve", type=int, default=5)
    dr.add_argument("--poll-minutes", type=float, default=10.0)
    dr.add_argument("--hours", type=float, default=10.0, help="stop after this long")
    sub.add_parser("replay")
    v = sub.add_parser("verify")
    v.add_argument("--part", choices=("full", "privacy", "compare"), required=True)
    sub.add_parser("collect")
    sub.add_parser("freeze")
    args = ap.parse_args(argv)
    setup_env()
    fn = {
        "select": cmd_select,
        "tune": cmd_tune,
        "prefetch": cmd_prefetch,
        "run": cmd_run,
        "drip": cmd_drip,
        "replay": cmd_replay,
        "verify": cmd_verify,
        "collect": cmd_collect,
        "freeze": cmd_freeze,
    }[args.cmd]
    out = fn(args)
    return asyncio.run(out) if asyncio.iscoroutine(out) else out


if __name__ == "__main__":
    raise SystemExit(main())
