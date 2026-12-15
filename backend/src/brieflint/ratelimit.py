"""Token buckets mirroring the CourtListener limits from env (SPEC §8, DECISIONS D2).

Buckets: `user` per minute / hour / day (requests) and `citations` per minute (citations).
A Citation Lookup request costs 1 `user` token in every window plus 1 `citations` token per
citation. Short waits (per-minute refill) are allowed; if the wait would exceed `max_wait_s`,
`BudgetExhausted` is raised and callers degrade to `unverifiable`.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

BUDGET_MESSAGE = "Checking limit reached. Try again later."


class BudgetExhausted(Exception):
    """The CourtListener allowance can't cover the request within the allowed wait."""


@dataclass
class TokenBucket:
    """Continuously refilling bucket: `capacity` tokens per `window_s` seconds."""

    capacity: float
    window_s: float
    clock: Callable[[], float] = time.monotonic
    tokens: float = field(init=False)
    _last: float = field(init=False)
    _blocked_until: float = field(init=False, default=0.0)

    def __post_init__(self) -> None:
        self.tokens = float(self.capacity)
        self._last = self.clock()

    def _refill(self) -> None:
        now = self.clock()
        if now > self._last:
            rate = self.capacity / self.window_s
            self.tokens = min(self.capacity, self.tokens + (now - self._last) * rate)
            self._last = now

    def wait_time(self, n: float) -> float:
        """Seconds until `n` tokens are available (inf if n exceeds capacity)."""
        if n > self.capacity:
            return float("inf")
        self._refill()
        now = self.clock()
        blocked = max(0.0, self._blocked_until - now)
        missing = n - self.tokens
        refill = 0.0 if missing <= 0 else missing * self.window_s / self.capacity
        return max(blocked, refill)

    def take(self, n: float) -> None:
        self._refill()
        self.tokens -= n

    def set_remaining(self, remaining: float) -> None:
        """Sync with the server's view (API Usage endpoint)."""
        self._refill()
        self.tokens = max(0.0, min(self.capacity, remaining))

    def block_until(self, monotonic_deadline: float) -> None:
        """After a 429: nothing is available before the deadline the server gave."""
        self._blocked_until = max(self._blocked_until, monotonic_deadline)


@dataclass
class LimitConfig:
    per_minute: int = 5
    per_hour: int = 50
    per_day: int = 125
    citations_per_minute: int = 60
    citation_batch_max: int = 250

    @classmethod
    def from_env(cls) -> LimitConfig:
        def get(name: str, default: int) -> int:
            raw = os.environ.get(name, "").strip()
            return int(raw) if raw else default

        d = cls()
        return cls(
            per_minute=get("CL_LIMIT_PER_MINUTE", d.per_minute),
            per_hour=get("CL_LIMIT_PER_HOUR", d.per_hour),
            per_day=get("CL_LIMIT_PER_DAY", d.per_day),
            citations_per_minute=get("CL_CITATIONS_PER_MINUTE", d.citations_per_minute),
            citation_batch_max=get("CL_CITATION_BATCH_MAX", d.citation_batch_max),
        )


class Budget:
    """All CourtListener buckets for one process."""

    def __init__(
        self,
        config: LimitConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_wait_s: float = 75.0,
    ) -> None:
        self.config = config
        self.clock = clock
        self.sleep = sleep
        self.max_wait_s = max_wait_s
        self.user = {
            "minute": TokenBucket(config.per_minute, 60, clock),
            "hour": TokenBucket(config.per_hour, 3600, clock),
            "day": TokenBucket(config.per_day, 86400, clock),
        }
        self.citations = TokenBucket(config.citations_per_minute, 60, clock)
        self.lock = asyncio.Lock()

    @property
    def max_citations_per_request(self) -> int:
        return max(1, min(self.config.citation_batch_max, self.config.citations_per_minute))

    def remaining_requests(self) -> int:
        """Requests available right now (smallest user bucket), for the `budget` event."""
        for b in self.user.values():
            b._refill()
        return int(min(b.tokens for b in self.user.values()))

    def _wait_for(self, citations: int) -> float:
        waits = [b.wait_time(1) for b in self.user.values()]
        waits.append(self.citations.wait_time(citations))
        return max(waits)

    async def acquire_lookup(self, citations: int) -> None:
        """Reserve one Citation Lookup request for `citations` citations, waiting briefly."""
        async with self.lock:
            wait = self._wait_for(citations)
            if wait > self.max_wait_s:
                raise BudgetExhausted(BUDGET_MESSAGE)
            if wait > 0:
                await self.sleep(wait)
            for b in self.user.values():
                b.take(1)
            self.citations.take(citations)

    def block(self, seconds: float, *, citations_only: bool = False) -> None:
        deadline = self.clock() + max(0.0, seconds)
        self.citations.block_until(deadline)
        if not citations_only:
            for b in self.user.values():
                b.block_until(deadline)

    def sync_from_usage(self, rows: list[dict]) -> None:
        """Apply `current_usage` rows from GET /api-usage/ (scope, window_seconds, remaining)."""
        by_window = {60: "minute", 3600: "hour", 86400: "day"}
        for row in rows:
            remaining = row.get("remaining")
            if remaining is None:
                continue
            scope, window = row.get("scope"), row.get("window_seconds")
            if scope == "user" and window in by_window:
                self.user[by_window[window]].set_remaining(float(remaining))
            elif scope == "citations" and window == 60:
                self.citations.set_remaining(float(remaining))
