"""CourtListener REST v4 client: Citation Lookup and opinion text (SPEC §4/§8, DECISIONS D2, D13).

Citation Lookup (POST /citation-lookup/, form field `text`) returns one object per citation found
in the text: `citation`, `normalized_citations`, `start_index`, `end_index`, `status`
(200 found, 300 ambiguous, 400 unknown reporter, 404 not found, 429 past the 250-per-request cap),
`error_message`, `clusters`.

We send only the normalized citation strings joined with "; ", never document text, in chunks
that fit the per-minute citation throttle. A request-level 429 carries `wait_until` (ISO-8601) in
the body; other 429s may carry `Retry-After`. 5xx and network errors back off with jitter; other
4xx errors are never retried.

Opinion text: GET /opinions/?cluster=<id> returns every opinion of a case in one request (D13).
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx

from brieflint.ratelimit import Budget, BudgetExhausted, Reservation

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://www.courtlistener.com/api/rest/v4"
SEPARATOR = "; "
# D13: fields requested from /opinions/ (field selection keeps responses small). Text fields are
# listed in the order of preference the v4 docs give: html_with_citations first.
TEXT_FIELDS = (
    "html_with_citations",
    "html_columbia",
    "html_lawbox",
    "xml_harvard",
    "html_anon_2020",
    "html",
    "plain_text",
)
OPINION_FIELDS = ("id", "cluster_id", "type", "author_str", "per_curiam", *TEXT_FIELDS)

Outcome = Literal["ok", "budget", "error", "unparsed"]


@dataclass
class LookupResult:
    key: str
    outcome: Outcome
    status: int | None = None  # per-citation status from CourtListener when outcome == "ok"
    clusters: list[dict[str, Any]] = field(default_factory=list)
    error_message: str = ""
    from_cache: bool = False


class CourtListenerError(Exception):
    """A non-retryable or exhausted-retries failure."""


def _wait_seconds(resp: httpx.Response, now: datetime) -> float | None:
    """Seconds to wait from a 429: body `wait_until` first, then `Retry-After`."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("wait_until"):
        try:
            until = datetime.fromisoformat(str(body["wait_until"]).replace("Z", "+00:00"))
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
            return max(0.0, (until - now).total_seconds())
        except ValueError:
            pass
    header = resp.headers.get("Retry-After")
    if header:
        if header.strip().isdigit():
            return float(header.strip())
        try:
            return max(0.0, (parsedate_to_datetime(header) - now).total_seconds())
        except (TypeError, ValueError):
            pass
    return None


class CourtListener:
    def __init__(
        self,
        token: str,
        budget: Budget,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_attempts: int = 4,
        backoff_base_s: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.token = token
        self.budget = budget
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0))
        self.max_attempts = max_attempts
        self.backoff_base_s = backoff_base_s
        self.sleep = sleep
        self.rand = rand
        self.now = now
        self.requests_made = 0  # every HTTP attempt, including retries
        self.throttled = 0  # 429 responses
        self.retries = 0  # attempts after the first, for any reason
        self.opinion_requests = 0  # successful GET /opinions/ calls (one per case)

    def stats_line(self) -> str:
        """One line for every live run: requests, 429s and retries (never document text)."""
        return (
            f"CourtListener: {self.requests_made} request(s), {self.throttled} rate-limit "
            f"(429) response(s), {self.retries} retry(ies)"
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def usage_rows(self) -> list[dict[str, Any]]:
        """GET /api-usage/ `current_usage` rows (D2). Its own throttle ("api_usage": 10/min,
        120/hour), not the `user` quota, so it isn't counted in the budget. Raises
        CourtListenerError on anything but 200."""
        try:
            resp = await self.client.get(
                f"{self.base_url}/api-usage/", headers={"Authorization": f"Token {self.token}"}
            )
        except httpx.HTTPError as exc:
            raise CourtListenerError("CourtListener usage request failed.") from exc
        if resp.status_code != 200:
            raise CourtListenerError(f"CourtListener usage error (HTTP {resp.status_code}).")
        rows = resp.json().get("current_usage") or []
        return [r for r in rows if isinstance(r, dict)]

    async def _request(
        self,
        method: str,
        url: str,
        *,
        label: str,
        acquire: Callable[[], Awaitable[Reservation]],
        **kwargs: Any,
    ) -> httpx.Response:
        """One API call with SPEC §8 retries: 429 waits (`wait_until` / `Retry-After`), 5xx and
        network errors back off with jitter, other 4xx are never retried. Returns the 200."""
        headers = {"Authorization": f"Token {self.token}"}
        for attempt in range(1, self.max_attempts + 1):
            reservation = await acquire()
            self.requests_made += 1
            if attempt > 1:
                self.retries += 1
                log.warning("%s retry (attempt %d)", label, attempt)
            try:
                resp = await self.client.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                self.budget.settle(reservation)
                log.warning("%s transport error (attempt %d): %s", label, attempt, type(exc))
                if attempt == self.max_attempts:
                    raise CourtListenerError("CourtListener could not be reached.") from exc
                await self.sleep(self._backoff(attempt))
                continue
            self.budget.settle(reservation)  # count it from its response (ratelimit.py)
            if resp.status_code == 200:
                return resp
            if resp.status_code == 429:
                self.throttled += 1
                wait = _wait_seconds(resp, self.now())
                log.warning("%s 429, wait %.0fs (attempt %d)", label, wait or -1, attempt)
                if wait is None:
                    wait = self._backoff(attempt)
                self.budget.block(wait)
                if wait > self.budget.max_wait_s or attempt == self.max_attempts:
                    raise BudgetExhausted("CourtListener asked us to wait.")
                continue  # acquire() sleeps until the block lifts
            if resp.status_code >= 500:
                log.warning("%s HTTP %d (attempt %d)", label, resp.status_code, attempt)
                if attempt == self.max_attempts:
                    raise CourtListenerError(f"CourtListener error (HTTP {resp.status_code}).")
                await self.sleep(self._backoff(attempt))
                continue
            # Other 4xx: never retried.
            log.warning("%s HTTP %d, not retrying", label, resp.status_code)
            if resp.status_code in (401, 403):
                raise CourtListenerError("CourtListener rejected the API token.")
            raise CourtListenerError(
                f"CourtListener refused the request (HTTP {resp.status_code})."
            )
        raise CourtListenerError("CourtListener could not be reached.")  # pragma: no cover

    async def _post_lookup(self, text: str, n_citations: int) -> list[dict[str, Any]]:
        resp = await self._request(
            "POST",
            f"{self.base_url}/citation-lookup/",
            label="citation-lookup",
            acquire=lambda: self.budget.acquire_lookup(n_citations),
            data={"text": text},
        )
        data = resp.json()
        if not isinstance(data, list):
            raise CourtListenerError("Unexpected response from CourtListener.")
        return data

    async def fetch_opinions(self, cluster_id: int) -> list[dict[str, Any]]:
        """Every opinion of one case in ONE request (DECISIONS D13): GET /opinions/?cluster=.

        Raises BudgetExhausted or CourtListenerError; the caller degrades to `unverifiable`.
        """
        resp = await self._request(
            "GET",
            f"{self.base_url}/opinions/",
            label="opinions",
            acquire=self.budget.acquire_request,
            params={"cluster": str(cluster_id), "fields": ",".join(OPINION_FIELDS)},
        )
        self.opinion_requests += 1
        data = resp.json()
        rows = data.get("results") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise CourtListenerError("Unexpected response from CourtListener.")
        if data.get("next"):
            log.warning("opinions: cluster %d has more than one page; using the first", cluster_id)
        return rows

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with full jitter in [0.5, 1.5) x base x 2^(attempt-1)."""
        return self.backoff_base_s * (2 ** (attempt - 1)) * (0.5 + self.rand())

    async def lookup_citations(self, keys: list[str]) -> dict[str, LookupResult]:
        """Look up unique normalized cites. Never raises for budget/errors: marks results."""
        pending = list(dict.fromkeys(k for k in keys if k))
        results: dict[str, LookupResult] = {}
        requeued: set[str] = set()
        size = self.budget.max_citations_per_request
        while pending:
            chunk, pending = pending[:size], pending[size:]
            text, offsets = "", {}
            for key in chunk:
                if text:
                    text += SEPARATOR
                offsets[len(text)] = key
                text += key
            try:
                rows = await self._post_lookup(text, len(chunk))
            except BudgetExhausted:
                for key in chunk + pending:
                    results[key] = LookupResult(key, "budget")
                return results
            except CourtListenerError as exc:
                for key in chunk:
                    results[key] = LookupResult(key, "error", error_message=str(exc))
                continue
            for row in rows:
                key = self._key_for(row, offsets)
                if key is None:
                    continue
                status = row.get("status")
                if status == 429 and key not in requeued:  # past the per-request cap: retry once
                    requeued.add(key)
                    pending.append(key)
                    continue
                results[key] = LookupResult(
                    key,
                    "ok",
                    status=status,
                    clusters=row.get("clusters") or [],
                    error_message=row.get("error_message") or "",
                )
            for key in chunk:
                if key not in results and key not in pending:
                    # CourtListener's parser didn't see a citation in what we sent.
                    results[key] = LookupResult(key, "unparsed")
        return results

    @staticmethod
    def _key_for(row: dict[str, Any], offsets: dict[int, str]) -> str | None:
        start = row.get("start_index")
        if isinstance(start, int):
            best = max((o for o in offsets if o <= start), default=None)
            if best is not None:
                return offsets[best]
        return None
