"""Record live opinion responses for test fixtures into tests/recorded/opinions/<cluster_id>.json.

Uses the same client call as the pipeline: one GET /opinions/?cluster=<id>&fields=... per case
(DECISIONS D13). Tests replay these with respx. The token is never written. Clusters that are
already recorded are skipped, so re-running costs nothing.

Usage (from backend/):
    uv run python scripts/record_opinions.py 8441479 783938 ...

Cost: one request per cluster not yet recorded, from the `user` budget (5/min, 50/hour, 125/day).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.ratelimit import Budget, LimitConfig

HERE = Path(__file__).resolve().parent
RECORDED = HERE.parent / "tests" / "recorded" / "opinions"


def recorded_path(cluster_id: int) -> Path:
    return RECORDED / f"{cluster_id}.json"


async def record(cluster_ids: list[int], token: str, base_url: str) -> None:
    captured: list[httpx.Response] = []

    async def on_response(response: httpx.Response) -> None:
        await response.aread()
        captured.append(response)

    client = httpx.AsyncClient(timeout=httpx.Timeout(60.0), event_hooks={"response": [on_response]})
    cl = CourtListener(token, Budget(LimitConfig.from_env()), base_url=base_url, client=client)
    RECORDED.mkdir(parents=True, exist_ok=True)
    try:
        for cid in cluster_ids:
            out = recorded_path(cid)
            if out.exists():
                print(f"{cid}: already recorded, skipped")
                continue
            captured.clear()
            rows = await cl.fetch_opinions(cid)
            resp = captured[-1]
            payload = {
                "cluster_id": cid,
                "endpoint": "GET /opinions/",
                "params": dict(resp.request.url.params),
                "note": "Recorded live by scripts/record_opinions.py. Public court data only.",
                "status_code": resp.status_code,
                "json": resp.json(),
            }
            out.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", "utf-8")
            kinds = [(r.get("type"), r.get("author_str") or "") for r in rows]
            print(f"{cid}: {len(rows)} opinion(s) {kinds} -> {out.name}")
    finally:
        print(cl.stats_line())
        await cl.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cluster_ids", nargs="+", type=int)
    args = parser.parse_args()
    for env in (HERE.parent.parent / ".env", HERE.parent / ".env"):
        load_dotenv(env, override=False)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN is not set (.env in repo root or backend/).", file=sys.stderr)
        return 1
    base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
    asyncio.run(record(args.cluster_ids, token, base_url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
