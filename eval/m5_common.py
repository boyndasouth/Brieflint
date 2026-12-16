"""Shared code for the M5 benchmark (DECISIONS D29-D32).

Records hold citation strings, labels, signals, stages, counts and row numbers: never excerpt,
claim or quote text, and never judge rationales. Judge exchanges (prompts hold claims and opinion
passages) go to eval/data/m5/ only, which is gitignored.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

from brieflint import llm, proposition
from brieflint.cache import Cache
from brieflint.claims import extract_claims
from brieflint.evidence import verify_absent
from brieflint.extract import Document
from brieflint.models import Evidence, Finding, Paragraph
from brieflint.opinion_text import from_slim
from brieflint.outcome import CheckOutcome
from brieflint.pipeline import CheckRun
from brieflint.quote_spans import attach_quotes
from brieflint.quotes import tokenize
from brieflint.verdict import decide

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m1_reporter_probe import core, prep_text

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "eval" / "data" / "lephantomcite"
REPORTS = ROOT / "eval" / "reports"
WORK = ROOT / "eval" / "data" / "m5"  # gitignored: judge exchanges, run state
ANSWERS = WORK / "llm_answers.json"
M4_ANSWERS = ROOT / "eval" / "data" / "m4_llm_answers.json"  # read-only extra source
TUNING_ROWS = REPORTS / "m5_tuning_rows.json"
HELDOUT_ROWS = REPORTS / "m5_heldout_rows.json"
FROZEN = REPORTS / "m5_frozen.json"

SEED = 20261216
# Rarest first (D30): a row belongs to the first of these it contains.
CATEGORIES = (
    "non_existent_citation",
    "case_name_mismatch",
    "misquote",
    "wrong_pincite",
    "content_misrepresentation",
)
OPTIONAL = "optional"
HELDOUT_ALLOC = {
    "non_existent_citation": 29,
    "case_name_mismatch": 32,
    "misquote": 28,
    "wrong_pincite": 12,
    "content_misrepresentation": 30,
    "clean": 25,
}
# D3 mapping: the check meant to catch each category. Wrong pincite needs C5 (not built).
INTENDED = {
    "non_existent_citation": "existence",
    "case_name_mismatch": "metadata",
    "misquote": "quote",
    "content_misrepresentation": "proposition",
    "wrong_pincite": "pinpoint",
}
IN_SCOPE = {c: c != "wrong_pincite" for c in CATEGORIES}

# Signals that mean a row hit the run's budget: the row is discarded and retried (D30 item 3).
BUDGET_SIGNALS = {"budget_exhausted", "quote_over_limit", "prop_over_limit"}
C1_SIGNALS = {
    "found",
    "not_found",
    "not_found_uncovered",
    "vendor_unindexed",
    "ambiguous",
    "unknown_reporter",
    "no_such_reporter",
    "reporter_out_of_range",
    "budget_exhausted",
    "lookup_error",
    "not_configured",
    "unresolved_short",
}
CHECK_OF_SIGNAL_PREFIX = (("quote_", "quote"), ("prop_", "proposition"))
# Why an unverifiable cite wasn't checked (D32 item 2), in priority order.
UNCHECKED_REASONS = (
    ("budget_exhausted", "budget"),
    ("quote_over_limit", "budget"),
    ("prop_over_limit", "budget"),
    ("unresolved_short", "full cite cut from the excerpt"),
    ("vendor_unindexed", "Westlaw/Lexis cite"),
    ("unknown_reporter", "reporter CourtListener doesn't cover"),
    ("lookup_error", "lookup error"),
    ("not_configured", "lookup not run"),
    ("quote_no_text", "no opinion text"),
    ("prop_no_text", "no opinion text"),
    ("quote_fetch_error", "opinion fetch error"),
    ("prop_fetch_error", "opinion fetch error"),
    ("quote_unverified", "evidence not verifiable"),
    ("prop_unverified", "evidence not verifiable"),
    ("prop_uncertain", "C4 uncertain (no decision)"),
)


# --- data ------------------------------------------------------------------------------------


def load_rows(split: str) -> list[dict]:
    path = DATA / f"{split}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def row_types(row: dict) -> dict[str, list[str]]:
    """Labelled citation (core form) -> its labels."""
    return {core(k): list(v) for k, v in (row.get("list_hallucination_types") or {}).items()}


def row_categories(row: dict) -> set[str]:
    return {c for v in row_types(row).values() for c in v if c in CATEGORIES}


def stratum(row: dict) -> str:
    cats = row_categories(row)
    return next((c for c in CATEGORIES if c in cats), "clean")


def documents(rows: list[dict]) -> list[list[Paragraph]]:
    return [[Paragraph(id="p1", text=prep_text(r["text"]))] for r in rows]


def select_heldout(rows: list[dict]) -> tuple[list[int], dict[str, list[int]]]:
    """D30: stratified sample, then one seeded order for the whole run."""
    strata: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        strata.setdefault(stratum(r), []).append(i)
    rng = random.Random(SEED)
    picked: dict[str, list[int]] = {}
    for s in sorted(strata):
        n = min(HELDOUT_ALLOC.get(s, 0), len(strata[s]))
        picked[s] = sorted(rng.sample(strata[s], n))
    order = sorted(i for ids in picked.values() for i in ids)
    random.Random(SEED + 1).shuffle(order)
    return order, picked


# --- pinning (D29 item 4) --------------------------------------------------------------------


def git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def rules_tree() -> str:
    """Git tree hash of the committed rule code. Refuses if it has uncommitted changes."""
    if git("status", "--porcelain", "--", "backend/src/brieflint"):
        raise SystemExit("backend/src/brieflint has uncommitted changes: commit before a run.")
    return git("rev-parse", "HEAD:backend/src/brieflint")


def prompt_hash() -> str:
    return hashlib.sha256(f"{llm.PROMPT_VERSION}\n{llm.SYSTEM}".encode()).hexdigest()[:16]


def judge_pins(model: str) -> dict[str, Any]:
    return {"groq_model": model, "temperature": 0, "prompt_hash": prompt_hash()}


def nli_revision(name: str) -> str:
    """Commit hash of the locally cached `main` snapshot of the NLI model ("" if not cached)."""
    from huggingface_hub import scan_cache_dir

    for repo in scan_cache_dir().repos:
        if repo.repo_id == name:
            for rev in repo.revisions:
                if "main" in rev.refs:
                    return rev.commit_hash
    return ""


def env_pins() -> dict[str, Any]:
    """D33 condition 1: NLI model and revision, uv.lock hash, eyecite and reporters-db."""
    import os
    from importlib.metadata import version

    from brieflint.nli import DEFAULT_MODEL

    name = os.environ.get("BRIEFLINT_NLI_MODEL", "").strip() or DEFAULT_MODEL
    lock = (ROOT / "backend" / "uv.lock").read_bytes().replace(b"\r\n", b"\n")
    return {
        "nli_model": name,
        "nli_revision": nli_revision(name),
        "uv_lock_sha256": hashlib.sha256(lock).hexdigest()[:16],
        "eyecite": version("eyecite"),
        "reporters_db": version("reporters-db"),
    }


# --- judge answers ---------------------------------------------------------------------------


def answer_key(model: str, msgs: list[dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps([model, msgs], ensure_ascii=False).encode()).hexdigest()


class AnswerStore:
    """Judge exchanges by (model, messages) hash. M4's answers are read as an extra source."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        for p in (M4_ANSWERS, ANSWERS):
            if p.exists():
                self.data.update(json.loads(p.read_text(encoding="utf-8")))

    def get(self, key: str) -> dict | None:
        e = self.data.get(key)
        return e["response"] if e else None

    def put(self, key: str, msgs: list[dict[str, str]], resp: dict) -> None:
        self.data[key] = {
            "prompt": llm.PROMPT_VERSION,
            "user": msgs[-1]["content"],
            "response": resp,
        }
        mine = json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}
        mine[key] = self.data[key]
        ANSWERS.parent.mkdir(parents=True, exist_ok=True)
        ANSWERS.write_text(json.dumps(mine, ensure_ascii=False, indent=1), encoding="utf-8")


class ModelRetired(RuntimeError):
    """Groq refused the pinned model: stop the run and tell the user (D29 item 4)."""


def _retired(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}".lower()
    return any(s in text for s in ("decommission", "model_not_found", "notfounderror"))


def groq_headers(resp: Any) -> dict[str, str]:
    hidden = getattr(resp, "_hidden_params", None) or {}
    out = {}
    for k, v in (hidden.get("additional_headers") or {}).items():
        key = str(k).lower().removeprefix("llm_provider-")
        if key.startswith("x-ratelimit-"):
            out[key] = str(v)
    return out


class Judge:
    """The judge's completion function for a run: stored answers first; live Groq only when
    `live` is set, under a call cap, spaced, and stopping on Groq's own requests-left header.

    `events` collects what happened per call so the harness can tell a budget or provider
    failure (row discarded, D30 item 3) from a product outcome."""

    def __init__(
        self,
        store: AnswerStore,
        *,
        model: str,
        live: bool,
        cap: int = 0,
        spacing_s: float = 20.0,
        reserve: int = 5,
        allow: Callable[[str], bool] | None = None,
    ) -> None:
        self.store, self.model, self.live = store, model, live
        self.cap, self.spacing_s, self.reserve = cap, spacing_s, reserve
        self.allow = allow  # live calls only for prompts this accepts (None: any prompt)
        self.calls = 0
        self.replayed = 0
        self.missing = 0
        self.events: list[str] = []
        self.stopped = ""
        self.retired = ""
        self.headers: dict[str, str] = {}
        self.seconds = 0.0  # spacing waits, excluded from latency (D32 item 8)
        self._last = 0.0

    async def __call__(self, model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]) -> dict:
        if model != self.model:
            raise RuntimeError(f"model {model} is not the pinned judge {self.model}")
        key = answer_key(model, msgs)
        stored = self.store.get(key)
        if stored is not None:
            self.replayed += 1
            return stored
        if not self.live or (self.allow is not None and not self.allow(msgs[-1]["content"])):
            self.missing += 1
            self.events.append("missing")
            raise RuntimeError("no stored answer (replay)")
        if self.retired:
            raise ModelRetired(self.retired)
        if self.stopped or self.calls >= self.cap:
            self.events.append("budget")
            raise RuntimeError(self.stopped or f"Groq call cap reached ({self.cap})")
        wait = self.spacing_s - (time.monotonic() - self._last)
        if wait > 0:
            self.seconds += wait
            await asyncio.sleep(wait)
        import litellm

        self.calls += 1
        self._last = time.monotonic()
        try:
            resp = await litellm.acompletion(
                model=model,
                messages=msgs,
                temperature=0,
                response_format=fmt,
                timeout=llm.TIMEOUT_S,
                num_retries=0,
            )
        except Exception as e:
            if _retired(e):
                self.retired = f"Groq refused the pinned model {model}: {type(e).__name__}"
                self.events.append("retired")
                raise ModelRetired(self.retired) from e
            self.events.append("provider_error")
            raise
        self.headers = groq_headers(resp) or self.headers
        left = self.headers.get("x-ratelimit-remaining-requests", "")
        if left.isdigit() and int(left) < self.reserve:
            self.stopped = f"Groq reports {left} requests left today: stopped calling Groq"
        dumped = resp.model_dump()
        self.store.put(key, msgs, dumped)
        self.events.append("live")
        return dumped


def replay_judge(store: AnswerStore, model: str) -> Callable[..., Awaitable[dict]]:
    return Judge(store, model=model, live=False)


# --- records ---------------------------------------------------------------------------------


def _check_of(signal: str) -> str:
    for prefix, check in CHECK_OF_SIGNAL_PREFIX:
        if signal.startswith(prefix):
            return check
    return "existence" if signal in C1_SIGNALS else "metadata"


def _diff_counts(f: Finding) -> dict[str, int]:
    out = {"words": 0, "subst_ops": 0, "subst_1to1": 0, "subst_words": 0, "ins": 0, "dele": 0}
    if f.quote is None:
        return out
    for d in f.quote.diff:
        nb, no = len(tokenize(d.brief)), len(tokenize(d.opinion))
        if d.op != "insert" and d.op != "gap":
            out["words"] += nb
        if d.op == "replace":
            out["subst_ops"] += 1
            out["subst_words"] += nb
            out["subst_1to1"] += nb == 1 and no == 1
        elif d.op == "insert":
            out["ins"] += no
        elif d.op == "delete":
            out["dele"] += nb
    return out


async def _opinion_text(cache: Cache, cluster_id: int, memo: dict[int, str]) -> str:
    if cluster_id not in memo:
        rows = (await cache.get_opinions([cluster_id])).get(cluster_id) or []
        ops = [o for o in (from_slim(cluster_id, r) for r in rows) if o is not None]
        memo[cluster_id] = "\n".join(o.text for o in ops)
    return memo[cluster_id]


async def build_records(
    line: int, row: dict, doc: Document, run: CheckRun, cache: Cache, memo: dict[int, str]
) -> tuple[list[dict], list[dict]]:
    """Per-citation records for one row (no text), plus the row's labelled cites that eyecite
    didn't extract. Uses the run's results and signals (same order as findings)."""
    types = row_types(row)
    by_id = {c.id: c for c in doc.citations}
    results = {r.id: r for r in run.results}
    claims = extract_claims(doc.text, doc.citations)
    keys = [c.lookup_key for c in doc.citations if c.kind == "full" and c.lookup_key]
    lookups = await cache.get_lookups(keys)
    # C3 strength per quote, in the order the pipeline appended them (pipeline._check_quotes).
    strengths: dict[str, list[bool]] = {}
    for q in attach_quotes(doc.text, doc.citations):
        owner = by_id.get(q.owner or "")
        if owner is None or owner.kind in ("statute", "other"):
            continue
        if results[owner.id].resolved is None:
            continue
        strong = q.strong
        if owner.kind in ("id", "short", "supra"):
            full = by_id.get(owner.resolves_to or "")
            strong = strong and full is not None and full.paragraph_id == owner.paragraph_id
        strengths.setdefault(owner.id, []).append(strong)

    records: list[dict] = []
    seen: set[str] = set()
    for c in doc.citations:
        res = results[c.id]
        sigs = run.signals.get(c.id, [])
        full = c if c.kind == "full" else by_id.get(c.resolves_to or "")
        hit = lookups.get(full.lookup_key) if full is not None and full.lookup_key else None
        labels = types.get(core(c.matched_text), [])
        if labels:
            seen.add(core(c.matched_text))
        outcomes, quotes = [], []
        qi = 0
        c4: dict | None = None
        for sig, f in zip(sigs, res.findings, strict=True):
            outcomes.append(
                {
                    "check": _check_of(sig),
                    "signal": sig,
                    "status": f.status,
                    "stage": f.stage,
                    "ev": bool(f.evidence and f.evidence.verified),
                }
            )
            if sig.startswith("quote_"):
                st = strengths.get(c.id, [])
                quotes.append(
                    {
                        "signal": sig,
                        "strong": st[qi] if qi < len(st) else None,
                        "score": f.confidence,
                        **_diff_counts(f),
                    }
                )
                qi += 1
            if sig.startswith("prop_") and f.proposition is not None:
                p = f.proposition
                terms = [t.model_dump() for t in p.key_terms]
                absent = None
                if p.label == "not_addressed" and terms and all(t["hits"] == 0 for t in terms):
                    cid = res.resolved.cluster_id if res.resolved else 0
                    text = await _opinion_text(cache, cid, memo)
                    absent = verify_absent([t["term"] for t in terms], text, "").verified
                c4 = {
                    "signal": sig,
                    "label": p.label,
                    "stage": f.stage,
                    "terms": terms,
                    "absent_verified": absent,
                }
        k = claims.get(c.id)
        records.append(
            {
                "line": line,
                "id": c.id,
                "cite": c.matched_text,
                "kind": c.kind,
                "resolves_to": c.resolves_to,
                "labels": labels,
                "verdict": res.verdict,
                "outcomes": outcomes,
                "quotes": quotes,
                "claim": (
                    {"signal": k.signal, "strong": k.strong, "where": k.where, "skip": k.skip}
                    if k is not None
                    else None
                ),
                "c4": c4,
                "cluster_id": res.resolved.cluster_id if res.resolved else None,
                "cl_status": hit.status if hit else None,
                "n_clusters": len(hit.clusters) if hit else 0,
            }
        )
    missed = [
        {"line": line, "cite": k, "labels": v}
        for k, v in types.items()
        if k not in seen and any(x in CATEGORIES or x == OPTIONAL for x in v)
    ]
    return records, missed


def outcome_objs(outcomes: Iterable[dict]) -> list[CheckOutcome]:
    """Rebuild CheckOutcomes from records so verdict.decide (the only verdict code) can run."""
    out = []
    for o in outcomes:
        ev = Evidence(verified=True) if o["ev"] else None
        f = Finding(check=o["check"], status=o["status"], summary="", evidence=ev)
        out.append(CheckOutcome(o["signal"], f))
    return out


def redecide(rec: dict, outcomes: list[dict] | None = None) -> str:
    return decide(rec["kind"], outcome_objs(rec["outcomes"] if outcomes is None else outcomes))


def row_status(run: CheckRun, judge: Judge | None, events_before: int) -> str:
    """'ok', or why the row must be discarded and retried (D30 item 3)."""
    if any(s in BUDGET_SIGNALS for sigs in run.signals.values() for s in sigs):
        return "budget"
    ev = judge.events[events_before:] if judge is not None else []
    if "retired" in ev:
        return "retired"
    if "budget" in ev:
        return "budget"
    if "provider_error" in ev:
        return "provider_error"
    return "ok"


# --- statistics ------------------------------------------------------------------------------


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float] | None:
    """Wilson score 95% interval for k successes in n trials (None when n = 0)."""
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def proposition_constants() -> dict[str, Any]:
    return {"MIN_KEY_TERMS": proposition.MIN_KEY_TERMS}


# --- metric definitions shared by the tuning analysis and the report (D32) -------------------

FLAG = ("problem", "warning")
STAGE_RANK = {"deterministic": 0, "nli": 1, "llm": 2}
INTENDED_RAN = {
    "metadata": lambda sigs: bool(sigs & {"name_ok", "name_partial", "name_mismatch"}),
    "quote": lambda sigs: bool(
        sigs
        & {
            "quote_ok",
            "quote_near_miss",
            "quote_not_found",
            "quote_not_found_weak",
            "quote_minority_opinion",
        }
    ),
    "proposition": lambda sigs: bool(
        sigs
        & {
            "prop_supported",
            "prop_contradicted",
            "prop_contradicted_weak",
            "prop_not_addressed",
            "prop_not_addressed_confirmed",
        }
    ),
}


def label_of(rec: dict) -> str:
    """'optional', the first category label, 'other_label', or 'clean'."""
    labs = rec["labels"]
    if OPTIONAL in labs:
        return "optional"
    cats = [x for x in CATEGORIES if x in labs]
    return cats[0] if cats else ("other_label" if labs else "clean")


def categories_of(rec: dict) -> list[str]:
    return [] if OPTIONAL in rec["labels"] else [x for x in CATEGORIES if x in rec["labels"]]


def is_checked(rec: dict, verdict: str | None = None, outcomes: list[dict] | None = None) -> bool:
    """D32 item 2: checked unless unverifiable, or a warning only C1 'ambiguous' causes."""
    verdict = verdict or rec["verdict"]
    outcomes = rec["outcomes"] if outcomes is None else outcomes
    if verdict in ("unverifiable", "not_checked"):
        return False
    if verdict == "warning":
        rest = [o for o in outcomes if o["signal"] != "ambiguous"]
        return redecide(rec, rest) in FLAG
    return True


def unchecked_reason(rec: dict, outcomes: list[dict] | None = None) -> str:
    sigs = [o["signal"] for o in (rec["outcomes"] if outcomes is None else outcomes)]
    for sig, reason in UNCHECKED_REASONS:
        if sig in sigs:
            return reason
    if "ambiguous" in sigs:
        return "ambiguous (several cases at this cite)"
    return "other"


def intended_flagged(rec: dict, category: str) -> bool:
    from brieflint.verdict import PROBLEM, WARNING

    check = INTENDED[category]
    return any(
        o["check"] == check and o["signal"] in (PROBLEM | WARNING) and o["signal"] != "ambiguous"
        for o in rec["outcomes"]
    )


def intended_ran(rec: dict, category: str) -> bool:
    check = INTENDED[category]
    if check == "pinpoint":
        return False
    sigs = {o["signal"] for o in rec["outcomes"]}
    if check == "existence":
        return bool(sigs & (C1_SIGNALS - {"unresolved_short", "budget_exhausted"}))
    return INTENDED_RAN[check](sigs)


def deciding_stage(rec: dict) -> str:
    """Stage of the most expensive finding behind the verdict (D32 item 6)."""
    from brieflint.verdict import PROBLEM, UNVERIFIABLE, WARNING

    cls = {"problem": PROBLEM, "warning": WARNING, "unverifiable": UNVERIFIABLE}.get(rec["verdict"])
    outs = [o for o in rec["outcomes"] if cls is None or o["signal"] in cls]
    return max((o["stage"] for o in outs), key=lambda s: STAGE_RANK.get(s, 0), default="")


def level1_outcomes(rec: dict) -> list[dict]:
    """Ablation level 1 (D31): C1 only; several clusters at the cite = ambiguous (no D9)."""
    out = []
    for o in rec["outcomes"]:
        if o["check"] != "existence":
            continue
        if o["signal"] == "found" and rec["n_clusters"] > 1:
            o = {**o, "signal": "ambiguous", "status": "unknown", "ev": False}
        out.append(o)
    return out


def outcomes_upto(rec: dict, checks: set[str]) -> list[dict]:
    return [o for o in rec["outcomes"] if o["check"] in checks]
