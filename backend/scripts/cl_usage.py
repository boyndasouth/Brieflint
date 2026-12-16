"""Print this account's CourtListener API limits and usage.

Endpoint: GET /api/rest/v4/api-usage/  (documented at
https://wiki.free.law/c/courtlistener/help/api/rest/v4/api-usage).
That endpoint has its own throttle (scope "api_usage", 10/min, 120/hour),
so calling it does not use up the main "user" quota.

Usage (from backend/):  uv run python scripts/cl_usage.py [--json]
Reads COURTLISTENER_TOKEN from .env (repo root or backend/). Never prints the token.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

URL = "https://www.courtlistener.com/api/rest/v4/api-usage/"


def fetch_usage(token: str) -> dict:
    """GET /api-usage/ (its own "api_usage" throttle, not the "user" quota). Raises on non-200."""
    resp = httpx.get(URL, headers={"Authorization": f"Token {token}"}, timeout=30)
    if resp.status_code != 200:
        retry = resp.headers.get("Retry-After")
        extra = f" (Retry-After: {retry})" if retry else ""
        raise RuntimeError(f"api-usage: HTTP {resp.status_code}{extra}: {resp.text[:300]}")
    return resp.json()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the raw JSON response")
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    for env in (here.parent.parent / ".env", here.parent / ".env"):
        load_dotenv(env, override=False)
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    if not token:
        print("COURTLISTENER_TOKEN is not set (.env in repo root or backend/).", file=sys.stderr)
        return 1

    try:
        data = fetch_usage(token)
    except (RuntimeError, httpx.HTTPError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data, indent=2))
        return 0

    membership = data.get("membership")
    if membership:
        active = "active" if membership.get("is_active") else "INACTIVE"
        print(f"Membership: {membership.get('level')} ({active})")
    else:
        print("Membership: none on file")
    print()
    header = (
        f"{'scope':<11} {'rate':<11} {'used':>6} {'limit':>6} {'remaining':>9} "
        f"{'window_s':>9}  {'blocked':<7} reset_at"
    )
    print(header)
    print("-" * len(header))
    for row in data.get("current_usage", []):
        print(
            f"{row.get('scope', ''):<11} {row.get('rate', ''):<11} {row.get('used', ''):>6} "
            f"{row.get('limit', ''):>6} {row.get('remaining', ''):>9} "
            f"{row.get('window_seconds', ''):>9}  {str(row.get('blocked', '')):<7} "
            f"{row.get('reset_at') or '-'}"
        )
    hist = data.get("historical_usage") or {}
    if hist:
        print(f"\nRequests over the last 15 days (total): {hist.get('total', '?')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
