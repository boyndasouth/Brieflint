"""Rolling-window limits mirroring the CourtListener limits from env (SPEC §8, DECISIONS D2).

Windows: `user` per minute / hour / day (requests) and `citations` per minute (citations).
A Citation Lookup request costs 1 `user` token in every window plus 1 `citations` token per
citation. Short waits (per-minute refill) are allowed; if the wait would exceed `max_wait_s`,
`BudgetExhausted` is raised and callers degrade to `unverifiable`.

A request is recorded when it is reserved and recorded again (moved to "now") when its response
arrives (`Budget.settle`). CourtListener counts a request when it arrives, which is after we
reserve it; with connection setup on the first request of a window, counting from the
reservation let the 6th request of a minute in about a second early (seven 429s in the M3 live
sample). Counting from the response is never earlier than the server's count.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

BUDGET_MESSAGE = "Checking limit reached. Try again later."


class BudgetExhausted(Exception):
    """The CourtListener allowance can't cover the request within the allowed wait."""


@dataclass
class SlidingWindow:
    """Exact rolling window, as CourtListener enforces: at most `limit` units in any `window_s`.

    (Token buckets that refill continuously were tried first and let 9 requests through in a
    rolling minute against a limit of 5; see DECISIONS D2.)
    """

    limit: float
    window_s: float
    clock: Callable[[], float] = time.monotonic
    _events: deque[list[float]] = field(init=False, default_factory=deque)  # [time, units]
    _blocked_until: float = field(init=False, default=0.0)

    def _prune(self, now: float) -> None:
        while self._events and self._events[0][0] <= now - self.window_s:
            self._events.popleft()

    def used(self) -> float:
        self._prune(self.clock())
        return sum(n for _, n in self._events)

    def remaining(self) -> float:
        return max(0.0, self.limit - self.used())

    def wait_time(self, n: float) -> float:
        """Seconds until `n` more units fit in the window (inf if n exceeds the limit)."""
        if n > self.limit:
            return float("inf")
        now = self.clock()
        self._prune(now)
        blocked = max(0.0, self._blocked_until - now)
        excess = self.used() + n - self.limit
        wait = 0.0
        for t, amount in self._events:  # oldest first: wait until enough of them expire
            if excess <= 0:
                break
            excess -= amount
            wait = t + self.window_s - now
        return max(blocked, wait)

    def take(self, n: float) -> list[float]:
        event = [self.clock(), n]
        self._events.append(event)
        return event

    def restamp(self, event: list[float]) -> None:
        """Move a recorded event to now (the response arrived), keeping time order."""
        event[0] = self.clock()
        if any(a[0] > b[0] for a, b in zip(self._events, list(self._events)[1:], strict=False)):
            self._events = deque(sorted(self._events, key=lambda e: e[0]))

    def set_remaining(self, remaining: float) -> None:
        """Sync with the server's view (API Usage endpoint): record the extra usage as of now."""
        extra = (self.limit - remaining) - self.used()
        if extra > 0:
            self.take(extra)

    def block_until(self, monotonic_deadline: float) -> None:
        """After a 429: nothing is available before the deadline the server gave."""
        self._blocked_until = max(self._blocked_until, monotonic_deadline)


# The window events recorded for one request, to restamp when its response arrives.
Reservation = list[tuple[SlidingWindow, list[float]]]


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
            "minute": SlidingWindow(config.per_minute, 60, clock),
            "hour": SlidingWindow(config.per_hour, 3600, clock),
            "day": SlidingWindow(config.per_day, 86400, clock),
        }
        self.citations = SlidingWindow(config.citations_per_minute, 60, clock)
        self.lock = asyncio.Lock()

    @staticmethod
    def settle(reservation: Reservation) -> None:
        """The response to a reserved request arrived: count it from now (see the module doc).
        Called after every attempt, whatever its status."""
        for window, event in reservation:
            window.restamp(event)

    @property
    def max_citations_per_request(self) -> int:
        return max(1, min(self.config.citation_batch_max, self.config.citations_per_minute))

    def remaining_requests(self) -> int:
        """Requests available right now (smallest user window), for the `budget` event."""
        return int(min(b.remaining() for b in self.user.values()))

    def _wait_for(self, citations: int) -> float:
        waits = [b.wait_time(1) for b in self.user.values()]
        waits.append(self.citations.wait_time(citations))
        return max(waits)

    async def acquire_lookup(self, citations: int) -> Reservation:
        """Reserve one Citation Lookup request for `citations` citations, waiting briefly."""
        async with self.lock:
            wait = self._wait_for(citations)
            if wait > self.max_wait_s:
                raise BudgetExhausted(BUDGET_MESSAGE)
            if wait > 0:
                await self.sleep(wait)
            res: Reservation = [(b, b.take(1)) for b in self.user.values()]
            res.append((self.citations, self.citations.take(citations)))
            return res

    async def acquire_request(self) -> Reservation:
        """Reserve one ordinary API request (e.g. an opinion fetch): `user` windows only."""
        async with self.lock:
            wait = max(b.wait_time(1) for b in self.user.values())
            if wait > self.max_wait_s:
                raise BudgetExhausted(BUDGET_MESSAGE)
            if wait > 0:
                await self.sleep(wait)
            return [(b, b.take(1)) for b in self.user.values()]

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
