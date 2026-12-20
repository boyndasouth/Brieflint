"""Public limits for the shared server (DECISIONS D39 items 1-2): checks per client IP per hour,
and the CourtListener day allowance above the owner's reserve.

Client IPs: read from one configurable header (`BRIEFLINT_CLIENT_IP_HEADER`, default
`x-forwarded-for`), rightmost entry, because a proxy appends the address it saw and a client can
only forge entries to the left of it. (Hugging Face's docs don't say which header its proxy sets;
this is checked on the deployed Space, D43.) `-` means the socket peer (local development). A
missing or unparsable value goes to one shared "unknown" bucket: never "no limit".

IPs are never logged or stored. They are HMAC'd with a random salt that lives only in memory and
is replaced every UTC day; only the hashes are kept, in memory, for the hour window.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime

from starlette.requests import Request

from brieflint.courtlistener import CourtListener, CourtListenerError

log = logging.getLogger(__name__)

UNKNOWN = "unknown"
HOUR_S = 3600.0


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() else default


def client_ip(request: Request) -> str | None:
    """The client's IP as the configured header reports it, or None if missing or unparsable."""
    header = (os.environ.get("BRIEFLINT_CLIENT_IP_HEADER", "").strip() or "x-forwarded-for").lower()
    if header == "-":
        raw = request.client.host if request.client else ""
    else:
        values = request.headers.getlist(header)
        raw = values[-1].split(",")[-1] if values else ""
    raw = raw.strip()
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


class IPLimiter:
    """`PER_IP_CHECKS_PER_HOUR` accepted checks per client, sliding hour."""

    def __init__(self, limit: int | None = None, clock: Callable[[], float] = time.time) -> None:
        self.limit = _int_env("PER_IP_CHECKS_PER_HOUR", 10) if limit is None else limit
        self.clock = clock
        self._day = ""
        self._salt = b""
        self._hits: dict[str, deque[float]] = {}
        self.unknown_today = 0  # accepted checks with no usable client IP (shown in /v1/budget)

    def _rotate(self) -> None:
        day = datetime.fromtimestamp(self.clock(), UTC).date().isoformat()
        if day != self._day:
            self._day, self._salt = day, secrets.token_bytes(32)
            self._hits.clear()  # old hashes can't be matched with a new salt
            self.unknown_today = 0

    def key(self, ip: str | None) -> str:
        self._rotate()
        if ip is None:
            return UNKNOWN
        return hmac.new(self._salt, ip.encode(), hashlib.sha256).hexdigest()[:32]

    def _window(self, key: str) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        now = self.clock()
        while hits and now - hits[0] >= HOUR_S:
            hits.popleft()
        return hits

    def left(self, key: str) -> int:
        return max(0, self.limit - len(self._window(key)))

    def retry_after(self, key: str) -> int:
        hits = self._window(key)
        return max(1, int(HOUR_S - (self.clock() - hits[0])) + 1) if hits else 1

    def record(self, key: str) -> None:
        self._window(key).append(self.clock())
        if key == UNKNOWN:
            self.unknown_today += 1


class CLPublic:
    """Keeps the limiter's day window in step with CourtListener's own count (so the owner's
    use of the same token counts too) and holds the reserve (D39 item 2)."""

    def __init__(
        self,
        cl: CourtListener,
        reserve: int | None = None,
        sync_every_s: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cl = cl
        self.cl.budget.day_reserve = (
            _int_env("CL_OWNER_RESERVE", 25) if reserve is None else reserve
        )
        self.sync_every_s = (
            float(_int_env("CL_USAGE_SYNC_SECONDS", 60)) if sync_every_s is None else sync_every_s
        )
        self.clock = clock
        self._last_sync = float("-inf")
        self.sync_failures = 0

    async def refresh(self) -> None:
        """At most once per `sync_every_s` (0: never). A failed sync keeps the local count."""
        if self.sync_every_s <= 0:
            return
        now = self.clock()
        if now - self._last_sync < self.sync_every_s:
            return
        self._last_sync = now
        try:
            rows = await self.cl.usage_rows()
        except (CourtListenerError, ValueError) as exc:
            self.sync_failures += 1
            log.warning(
                "courtlistener usage sync failed (%s); using the local count", type(exc).__name__
            )
            return
        self.cl.budget.sync_from_usage(rows)

    def public_left(self) -> int:
        return self.cl.budget.public_day_left()
