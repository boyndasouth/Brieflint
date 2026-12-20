"""Public Groq budget for the server (DECISIONS D39 item 3).

`GroqDay` is process-wide: a cap of `GROQ_PUBLIC_DAILY_CAP` judge calls per UTC day, counted in
the production database (counts only), plus "exhausted" when Groq itself says the day is used up.
`CheckGate` is per check: it wraps the judge's completion function and decides, per call:

- cap reached, or Groq out earlier in this check: no call; the claim is decided without AI review;
- 429 with `x-ratelimit-remaining-requests` = 0 (Groq: "Always refers to Requests Per Day"), or a
  `retry-after` of 60 s or more (no per-minute window asks for that): Groq is out for the rest of
  the check;
- 429 with `retry-after` <= `GROQ_SHORT_WAIT_MAX_SECONDS` (20): wait once for this claim, retry,
  as long as the check's waits stay within `GROQ_MAX_WAIT_PER_CHECK_SECONDS` (60) in total;
- any other 429 (longer wait, or no `retry-after`): this claim falls back, the next one tries.

Headers documented at https://console.groq.com/docs/rate-limits (read 2026-12-20): `retry-after`
"In seconds", "only set if you hit the rate limit and status code 429 is returned". The docs don't
show 429 bodies, so the body is never read (and never logged).

The eval harness doesn't use this: it brings its own judge (m5_common.Judge).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from brieflint import llm
from brieflint.cache import Cache
from brieflint.llm import Complete

log = logging.getLogger(__name__)

NOTE_DAILY = (
    "AI review isn't available right now (daily limit). Checked by automated comparison only."
)
NOTE_BUSY = "AI review was busy. Checked by automated comparison only."
COUNTER = "groq"
DAILY_RETRY_AFTER_S = 60.0  # no per-minute limit asks for a wait this long

Kind = Literal["daily", "short", "busy"]


class LLMUnavailable(Exception):
    """Groq wasn't asked, or refused for rate limits; the claim is decided without it."""


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.lstrip("-").isdigit() else default


def _headers_of(exc: BaseException) -> dict[str, str]:
    out: dict[str, str] = {}
    response = getattr(exc, "response", None)
    raw = getattr(response, "headers", None)
    for source in (
        raw,
        getattr(exc, "headers", None),
        getattr(exc, "litellm_response_headers", None),
    ):
        if not source:
            continue
        try:
            items = source.items()
        except AttributeError:
            continue
        for k, v in items:
            key = str(k).lower().removeprefix("llm_provider-")
            out.setdefault(key, str(v))
    return out


def _seconds(value: str | None) -> float | None:
    """`retry-after` seconds ("2", "2.5") or a Groq reset value ("2m59.56s", "1h2m3s")."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?", value)
    if not m or not any(m.groups()):
        return None
    h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + s


def _remaining_requests(headers: dict[str, str]) -> int | None:
    raw = headers.get("x-ratelimit-remaining-requests", "").strip()
    return int(raw) if raw.lstrip("-").isdigit() else None


def classify_429(exc: BaseException, short_max_s: float) -> tuple[Kind, float | None] | None:
    """None if `exc` isn't a 429. Uses headers only."""
    status = getattr(exc, "status_code", None)
    response = getattr(exc, "response", None)
    if status != 429 and getattr(response, "status_code", None) != 429:
        return None
    h = _headers_of(exc)
    wait = _seconds(h.get("retry-after"))
    remaining = _remaining_requests(h)
    if (remaining is not None and remaining <= 0) or (
        wait is not None and wait >= DAILY_RETRY_AFTER_S
    ):
        return "daily", wait
    if wait is not None and wait <= short_max_s:
        return "short", wait
    return "busy", wait


def _utc_day(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).date().isoformat()


def _seconds_to_midnight(now: float) -> float:
    dt = datetime.fromtimestamp(now, UTC)
    midnight = datetime(dt.year, dt.month, dt.day, tzinfo=UTC) + timedelta(days=1)
    return (midnight - dt).total_seconds()


class GroqDay:
    def __init__(
        self, store: Cache, cap: int | None = None, clock: Callable[[], float] = time.time
    ) -> None:
        self.store = store
        self.cap = _int_env("GROQ_PUBLIC_DAILY_CAP", 80) if cap is None else cap
        self.clock = clock
        self.exhausted_until = 0.0

    @property
    def day(self) -> str:
        return _utc_day(self.clock())

    async def used(self) -> int:
        return await self.store.get_count(COUNTER, self.day)

    async def add(self) -> int:
        return await self.store.add_count(COUNTER, self.day, 1)

    async def available(self) -> bool:
        if self.clock() < self.exhausted_until:
            return False
        return await self.used() < self.cap

    def mark_exhausted(self, seconds: float | None) -> None:
        now = self.clock()
        wait = seconds if seconds is not None and seconds > 0 else _seconds_to_midnight(now)
        self.exhausted_until = max(self.exhausted_until, now + wait)


class CheckGate:
    """The judge's completion function for one check, under the public Groq budget."""

    def __init__(
        self,
        day: GroqDay,
        inner: Complete | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        short_max_s: float | None = None,
        max_wait_per_check_s: float | None = None,
        privacy_mode: bool = False,
    ) -> None:
        self.day = day
        self.privacy_mode = privacy_mode  # D25: a second guard; judge() already refuses
        self.inner = inner  # None: the real LiteLLM call, looked up at call time
        self.sleep = sleep
        self.short_max_s = (
            float(_int_env("GROQ_SHORT_WAIT_MAX_SECONDS", 20))
            if short_max_s is None
            else short_max_s
        )
        self.max_wait_per_check_s = (
            float(_int_env("GROQ_MAX_WAIT_PER_CHECK_SECONDS", 60))
            if max_wait_per_check_s is None
            else max_wait_per_check_s
        )
        self.out = False  # Groq unavailable for the rest of this check
        self.waited_s = 0.0
        self._note: str | None = None
        self._waited_this_claim = False

    # --- per claim (proposition.check_claim) -----------------------------------------------

    def begin_claim(self) -> None:
        self._note = None
        self._waited_this_claim = False

    def blocked(self) -> bool:
        """True if this claim mustn't call Groq at all (out earlier in this check)."""
        if self.out:
            self._note = NOTE_DAILY
        return self.out

    def note(self) -> str | None:
        """Why this claim got no AI review, if the budget was the reason."""
        return self._note

    # --- the completion function -----------------------------------------------------------

    async def _call(
        self, model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]
    ) -> dict[str, Any]:
        llm.assert_allowed(self.privacy_mode)  # every attempt, retries and fallbacks included
        return await (self.inner or llm._litellm_complete)(model, msgs, fmt)

    async def complete(
        self, model: str, msgs: list[dict[str, str]], fmt: dict[str, Any]
    ) -> dict[str, Any]:
        if not model.startswith("groq/"):
            return await self._call(model, msgs, fmt)
        if self.out or not await self.day.available():
            self.out = True
            self._note = NOTE_DAILY
            raise LLMUnavailable("daily")
        while True:
            try:
                resp = await self._call(model, msgs, fmt)
            except Exception as exc:
                kind = classify_429(exc, self.short_max_s)
                if kind is None:
                    await self.day.add()  # it reached Groq; count it
                    raise
                what, wait = kind
                within_cap = self.waited_s + (wait or 0.0) <= self.max_wait_per_check_s
                if what == "short" and not self._waited_this_claim and within_cap:
                    self._waited_this_claim = True
                    self.waited_s += wait or 0.0
                    log.info("groq: short rate limit, waiting %.1fs", wait or 0.0)
                    await self.sleep(wait or 0.0)
                    continue
                if what == "daily":
                    self.out = True
                    self.day.mark_exhausted(wait)
                    self._note = NOTE_DAILY
                    log.warning("groq: daily limit reached; AI review off for this check")
                else:
                    self._note = NOTE_BUSY
                    log.info("groq: rate limited; this claim falls back to automated comparison")
                raise LLMUnavailable(what) from None
            await self.day.add()
            headers = resp.get("_ratelimit") or {}
            left = _remaining_requests(headers)
            if left is not None and left <= 0:
                self.out = True
                self.day.mark_exhausted(_seconds(headers.get("x-ratelimit-reset-requests")))
            return resp
