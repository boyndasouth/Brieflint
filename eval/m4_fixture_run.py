"""M4 exit check on fixtures 1-3 with the real NLI model and no live calls.

CourtListener is replayed from backend/tests/recorded/ and the LLM judge from
backend/tests/recorded/llm/ (an unrecorded prompt fails that claim, it never goes live). Each
fixture runs twice: fast (C1-C3, the M3 behaviour) and full (C1-C4), so "no new problems on
correct cites" is the set of cites that are problems in full but not in fast.

Writes eval/reports/m4_fixtures.json: cites, verdicts, C4 labels and stages, counts. No claim text
or opinion text is written.

Usage (from repo root): uv run --project backend --extra nli python eval/m4_fixture_run.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Never

import httpx
import respx

from brieflint import llm, pipeline
from brieflint.cache import SQLiteCache
from brieflint.courtlistener import CourtListener
from brieflint.evidence import strip_unverified
from brieflint.extract import paragraphs_from_text
from brieflint.models import CitationResult
from brieflint.nli import get_nli
from brieflint.outcome import CheckOutcome
from brieflint.pipeline import CheckRun, run_check
from brieflint.ratelimit import Budget, LimitConfig
from brieflint.verdict import decide

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
from conftest import (  # the recorded-response helpers the tests use
    FIXTURES,
    mock_recorded_lookup,
    mock_recorded_opinions,
    recorded_llm,
)

ROOT = Path(__file__).resolve().parent.parent


def offline_env() -> None:
    """Replay only: no CourtListener token, no real LLM key, no model download."""
    os.environ["HF_HUB_OFFLINE"] = "1"  # the model is in the local cache
    os.environ["GROQ_API_KEY"] = "replay"  # providers() needs a key; every call is replayed
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["GEMINI_FALLBACK"] = "false"
    os.environ["BRIEFLINT_NLI"] = "on"
    os.environ.pop("COURTLISTENER_TOKEN", None)


STEMS = ["mata_excerpt", "clean_excerpt", "altered_excerpt"]
LLM_STEMS = ["clean_excerpt", "altered_excerpt"]
OUT = ROOT / "eval" / "reports" / "m4_fixtures.json"


async def _no_live(*a: object, **k: object) -> Never:
    raise RuntimeError("live LLM call blocked")


CAPTURED: list[
    tuple[str, list[CheckOutcome]]
] = []  # (kind, outcomes) per decide() call, in result order


def _capture(kind: str, outcomes: Iterable[CheckOutcome]) -> str:
    outs = list(outcomes)
    CAPTURED.append((kind, outs))
    return decide(kind, outs)


def without_c3(
    results: list[CitationResult], captured: list[tuple[str, list[CheckOutcome]]]
) -> dict[str, str]:
    """Each cite's verdict with C3's outcomes removed (C1, C2 and C4 only), so a cite that is
    already a quote problem can't hide a C4 false alarm."""
    return {
        r.id: decide(kind, [o for o in outs if o.finding.check != "quote"])
        for r, (kind, outs) in zip(results, captured, strict=True)
    }


async def run(stem: str, depth: str, nli: Any, complete: Any) -> tuple[CheckRun, int]:
    async def sleep(s: float) -> None:
        return None

    budget = Budget(LimitConfig(), sleep=sleep)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        route = mock_recorded_opinions(router)
        cl = CourtListener("replay", budget, client=httpx.AsyncClient(), sleep=sleep)
        text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
        try:
            r = await run_check(
                paragraphs_from_text(text),
                cl=cl,
                cache=SQLiteCache(":memory:"),
                depth=depth,
                nli=nli if depth == "full" else None,
                llm_complete=complete,
            )
        finally:
            await cl.aclose()
    return r, len(route.calls)


def row(res: CitationResult) -> dict:
    out = {
        "id": res.id,
        "cite": res.matched_text,
        "kind": res.kind,
        "verdict": res.verdict,
    }
    for f in res.findings:
        if f.check == "proposition":
            out["c4"] = {
                "status": f.status,
                "stage": f.stage,
                "label": f.proposition.label if f.proposition else "",
                "summary": f.summary,
                "evidence_verified": bool(f.evidence and f.evidence.verified),
                "key_terms": [t.model_dump() for t in f.proposition.key_terms]
                if f.proposition
                else [],
            }
    return out


async def main() -> int:
    offline_env()
    llm._litellm_complete = _no_live  # belt and braces: replay only
    pipeline.decide = _capture
    t0 = time.monotonic()
    nli = get_nli()
    if nli is None:
        print("NLI model not available (install the 'nli' extra).", file=sys.stderr)
        return 1
    complete = recorded_llm(*LLM_STEMS)
    report: dict = {"nli_model": getattr(nli, "name", ""), "fixtures": {}}
    ok = True
    for stem in STEMS:
        CAPTURED.clear()
        fast, fast_fetches = await run(stem, "fast", None, complete)
        base = without_c3(fast.results, CAPTURED)  # C1 and C2 only
        n_calls = len(complete.calls)
        CAPTURED.clear()
        full, full_fetches = await run(stem, "full", nli, complete)
        c4_only = without_c3(full.results, CAPTURED)  # C1, C2 and C4
        new_problems_c3_off = [
            r.matched_text
            for r in full.results
            if c4_only[r.id] == "problem" and base[r.id] != "problem"
        ]
        stripped = strip_unverified(full.results)
        fast_problems = {r.id for r in fast.results if r.verdict == "problem"}
        new_problems = [
            r.matched_text
            for r in full.results
            if r.verdict == "problem" and r.id not in fast_problems
        ]
        unverified_shown = sum(
            1
            for r in full.results
            for f in r.findings
            if (f.evidence and not f.evidence.verified and f.evidence.snippet)
            or (f.proposition and f.proposition.passage_text and not f.evidence.verified)
        )
        report["fixtures"][stem] = {
            "opinion_fetches": {"fast": fast_fetches, "full": full_fetches},
            "propositions_checked": full.propositions_checked,
            "propositions_over_limit": full.propositions_over_limit,
            "stages": full.stages,
            "nli_calls": full.nli_calls,
            "llm_calls_replayed": len(complete.calls) - n_calls,
            "llm_failures": full.llm_failures,
            "llm_downgrades": full.llm_downgrades,
            "stripped_by_last_guard": stripped,
            "unverified_text_shown": unverified_shown,
            "problems_fast": sorted(r.matched_text for r in fast.results if r.verdict == "problem"),
            "new_problems_full": new_problems,
            "new_problems_c3_off": new_problems_c3_off,
            "verdict_changes": [
                {"cite": b.matched_text, "fast": a.verdict, "full": b.verdict}
                for a, b in zip(fast.results, full.results, strict=True)
                if a.verdict != b.verdict
            ],
            "citations": [row(r) for r in full.results],
        }
        print(
            f"{stem}: C4 checked {full.propositions_checked}, stages {full.stages}, "
            f"llm replayed {len(complete.calls) - n_calls}, failures {full.llm_failures}, "
            f"downgrades {full.llm_downgrades}, new problems {new_problems}, "
            f"new problems with C3 off {new_problems_c3_off}, "
            f"unverified shown {unverified_shown}, stripped {stripped}"
        )
        if unverified_shown or stripped:
            ok = False
    report["seconds"] = round(time.monotonic() - t0, 1)
    OUT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"-> {OUT.relative_to(ROOT)} ({report['seconds']} s)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
