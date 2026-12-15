"""Record live LLM judge responses for fixtures 2 and 3 into tests/recorded/llm/<fixture>.json.

CourtListener is replayed from tests/recorded/ (0 requests). Runs C4 with no NLI, so every claim
reaches the judge and the recordings cover every path the tests take (the prompt doesn't depend
on NLI). Each response is stored under a hash of the prompt messages; the prompt text itself is
not stored. The API key is never written.

Usage (from backend/, with GROQ_API_KEY in .env):
    uv run python scripts/record_llm.py                    # Groq, fixtures 2 and 3
    uv run python scripts/record_llm.py --gemini 2         # Gemini, first 2 claims of fixture 3

Cost: one call per C4 claim (about 18 Groq calls in all). Hard caps: --max-groq (default 20) and
--max-gemini (default 5); the script stops before going over. Groq's limit is 10 requests/min,
and 8K tokens/min (a call is ~1.5-2K tokens), so calls
are spaced 20 s apart.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import respx
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent / "tests"
OUT = TESTS / "recorded" / "llm"
sys.path.insert(0, str(TESTS))

from conftest import FIXTURES, mock_recorded_lookup, mock_recorded_opinions  # noqa: E402

from brieflint import llm  # noqa: E402
from brieflint.cache import SQLiteCache  # noqa: E402
from brieflint.courtlistener import CourtListener  # noqa: E402
from brieflint.extract import paragraphs_from_text  # noqa: E402
from brieflint.nli import NLIScore  # noqa: E402
from brieflint.pipeline import run_check  # noqa: E402
from brieflint.ratelimit import Budget, LimitConfig  # noqa: E402

SPACING_S = 20.0  # Groq: 10 requests/min but 8K tokens/min; a call is ~1.5-2K tokens


def prompt_key(msgs: list[dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps(msgs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Neutral:
    """Warms the cache: makes C4 'available' without any LLM call (privacy mode)."""

    name = "neutral"

    def scores(self, claim: str, passages: list[str]) -> list[NLIScore]:
        return [NLIScore(0.0, 1.0, 0.0) for _ in passages]


async def warm_cache(stem: str, cache: SQLiteCache) -> None:
    """Load the fixture's lookups and opinions into `cache` from the recorded responses."""

    async def no_sleep(s: float) -> None:
        return None

    budget = Budget(LimitConfig(), sleep=no_sleep)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        mock_recorded_opinions(router)
        cl = CourtListener("replay", budget, client=httpx.AsyncClient(), sleep=no_sleep)
        text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
        try:
            await run_check(
                paragraphs_from_text(text), cl=cl, cache=cache, privacy_mode=True, nli=Neutral()
            )
        finally:
            await cl.aclose()


def user_key(msgs: list[dict[str, str]]) -> str:
    return hashlib.sha256(
        json.dumps(msgs[-1]["content"], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


async def record(
    stem: str,
    provider: str,
    limit: int,
    counter: dict[str, int],
    only: list[str] | None = None,
    only_claim: list[str] | None = None,
    dry_run: bool = False,
) -> None:
    cache = SQLiteCache(":memory:")
    await warm_cache(stem, cache)
    out = OUT / (f"{stem}.json" if provider == "groq" else "gemini_fallback.json")
    existing = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"exchanges": []}
    have = {e["key"] for e in existing["exchanges"]}
    exchanges = list(existing["exchanges"])
    last = [0.0]
    model = llm.providers()[0][1] if provider == "groq" else llm.DEFAULT_GEMINI_MODEL

    async def complete(_model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]) -> dict:
        key = prompt_key(msgs)
        hit = next((e for e in exchanges if e["key"] == key), None)
        if hit is not None:
            return hit["response"]
        user = msgs[-1]["content"]
        cited = user.split("Cited case: ", 1)[-1].split("\n", 1)[0].lower()
        stmt = user.split("Statement: ", 1)[-1].split("\nCited case: ", 1)[0].lower()
        selected = only is None or (
            any(o.lower() in cited for o in only)
            and (not only_claim or any(c.lower() in stmt for c in only_claim))
        )
        if dry_run:
            print(f"  would call: {selected}  case: {cited[:50]!r}")
            selected = False
        if not selected:
            # Not selected for re-recording: replay the answer recorded with an older prompt.
            uk = user_key(msgs)
            old = [e for e in exchanges if e.get("user_key") == uk]
            if old:
                return sorted(old, key=lambda e: e["prompt"])[-1]["response"]
        if counter[provider] >= limit:
            raise RuntimeError(f"{provider} call cap reached ({limit})")
        wait = SPACING_S - (time.monotonic() - last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        counter[provider] += 1
        last[0] = time.monotonic()
        raw = await llm._litellm_complete(model, msgs, fmt)
        resp = {
            "choices": [{"message": {"content": raw["choices"][0]["message"]["content"]}}],
            "usage": {
                k: (raw.get("usage") or {}).get(k) for k in ("prompt_tokens", "completion_tokens")
            },
        }
        exchanges.append(
            {
                "key": key,
                "user_key": user_key(msgs),
                "prompt": llm.PROMPT_VERSION,
                "provider": provider,
                "model": model,
                "response": resp,
            }
        )
        return resp

    text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
    run = await run_check(paragraphs_from_text(text), cl=None, cache=cache, llm_complete=complete)
    await cache.close()
    new = [e for e in exchanges if e["key"] not in have]
    payload = {
        "note": "Recorded live by scripts/record_llm.py. key: hash of the prompt messages; "
        "user_key: hash of the user message (claim + passages) only; prompt: the judge prompt "
        "version it was recorded with (v1 = before D26). The prompt itself is not stored.",
        "exchanges": exchanges,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    labels = [json.loads(e["response"]["choices"][0]["message"]["content"])["label"] for e in new]
    print(
        f"{stem}: {len(new)} new {provider} response(s) {labels}, {run.propositions_checked} "
        f"claims, downgrades {run.llm_downgrades}, failures {run.llm_failures} -> {out.name}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", nargs="*", default=["clean_excerpt", "altered_excerpt"])
    ap.add_argument("--gemini", type=int, default=0, help="record N Gemini calls on fixture 3")
    ap.add_argument("--max-groq", type=int, default=20)
    ap.add_argument("--max-gemini", type=int, default=5)
    ap.add_argument(
        "--only",
        nargs="*",
        help="re-record only claims whose cited case name contains one of these (any case); "
        "others replay",
    )
    ap.add_argument("--only-claim", nargs="*", help="...and whose claim contains one of these")
    ap.add_argument("--dry-run", action="store_true", help="print what would be called; no calls")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    for env in (HERE.parent.parent / ".env", HERE.parent / ".env"):
        load_dotenv(env, override=False)
    counter = {"groq": 0, "gemini": 0}
    if args.gemini:
        if not os.environ.get("GEMINI_API_KEY", "").strip():
            print("GEMINI_API_KEY is not set.", file=sys.stderr)
            return 1
        # Only Gemini: the recorded responses replay the fallback path in tests.
        os.environ["GROQ_API_KEY"] = ""
        os.environ["GEMINI_FALLBACK"] = "true"
        asyncio.run(record("altered_excerpt", "gemini", min(args.gemini, args.max_gemini), counter))
    else:
        if not os.environ.get("GROQ_API_KEY", "").strip():
            print("GROQ_API_KEY is not set.", file=sys.stderr)
            return 1
        os.environ["GEMINI_FALLBACK"] = "false"
        for stem in args.fixtures:
            asyncio.run(
                record(
                    stem,
                    "groq",
                    args.max_groq,
                    counter,
                    args.only,
                    args.only_claim,
                    args.dry_run,
                )
            )
    print(f"live calls: {counter}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
