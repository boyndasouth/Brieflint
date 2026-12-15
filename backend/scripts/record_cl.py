"""Record live Citation Lookup responses for test fixtures into tests/recorded/.

Runs the same extraction, D7 local checks, chunking and client as `brieflint check`, against the
live API (no cache), and saves each request's form text with the response status, Retry-After
header and JSON body. Tests replay these with respx. The token is never written.

Usage (from backend/):
    uv run python scripts/record_cl.py \\
        tests/fixtures/mata_excerpt.txt tests/fixtures/clean_excerpt.txt

Cost: one Citation Lookup request per fixture (each uses <= 60 citations of the per-minute
citation throttle and 1 request of the 5/min, 50/hour, 125/day `user` budget).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from dotenv import load_dotenv

from brieflint import existence
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import extract, paragraphs_from_text
from brieflint.ratelimit import Budget, LimitConfig

HERE = Path(__file__).resolve().parent
RECORDED = HERE.parent / "tests" / "recorded"


def recorded_path(fixture: Path) -> Path:
    return RECORDED / f"{fixture.stem}.citation_lookup.json"


async def record(fixture: Path, token: str, base_url: str) -> Path:
    exchanges: list[dict] = []

    async def on_response(response: httpx.Response) -> None:
        await response.aread()
        form = parse_qs(response.request.content.decode("utf-8"))
        exchanges.append(
            {
                "request_text": form.get("text", [""])[0],
                "status_code": response.status_code,
                "retry_after": response.headers.get("Retry-After"),
                "json": response.json(),
            }
        )

    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0), event_hooks={"response": [on_response]})
    cl = CourtListener(token, Budget(LimitConfig()), base_url=base_url, client=client)
    cites = extract(paragraphs_from_text(fixture.read_text(encoding="utf-8")))
    keys = [
        c.lookup_key
        for c in cites
        if c.kind == "full" and c.lookup_key and existence.local_check(c) is None
    ]
    try:
        results = await cl.lookup_citations(keys)
    finally:
        await cl.aclose()
    out = recorded_path(fixture)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "fixture": fixture.name,
        "endpoint": "POST /citation-lookup/",
        "note": "Recorded live by scripts/record_cl.py. Public court data only.",
        "exchanges": exchanges,
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    statuses = sorted({(r.outcome, r.status) for r in results.values()}, key=str)
    print(f"{fixture.name}: {len(keys)} cites, {cl.requests_made} request(s) -> {out}")
    print(f"  outcomes/statuses: {statuses}")
    print(f"  {cl.stats_line()}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fixtures", nargs="+", type=Path)
    args = parser.parse_args()
    for env in (HERE.parent.parent / ".env", HERE.parent / ".env"):
        load_dotenv(env, override=False)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN is not set (.env in repo root or backend/).", file=sys.stderr)
        return 1
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    for fixture in args.fixtures:
        asyncio.run(record(fixture, token, base_url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
