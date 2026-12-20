"""Check jobs for the SSE transport (DECISIONS D38).

A job is one check: started by POST /v1/checks, streamed by GET /v1/checks/{id}/events. Events
live in memory only, so a dropped connection can resume with Last-Event-ID. A job is deleted once
its last event (`done` or `error`) has been sent (after `delivered_grace` seconds: a write to a
connection the client already dropped also "sends", and the client must still be able to resume),
or `keep_seconds` after it ends. A job nobody is
listening to is cancelled after `orphan_grace` seconds, so a closed pane doesn't keep spending the
shared CourtListener and Groq budgets.

Paragraph text is held only by the running task and dropped when it ends. Citation events can
quote the brief (matched text, quotes, claims); they stay in memory until deleted as above and
are never logged or stored.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

log = logging.getLogger(__name__)

TERMINAL = ("done", "error")


@dataclass(frozen=True)
class Event:
    id: int
    name: str
    data: str  # JSON


@dataclass
class Job:
    check_id: str
    citation_count: int
    events: list[Event] = field(default_factory=list)
    finished: bool = False
    finished_at: float = 0.0
    listeners: int = 0
    task: asyncio.Task[None] | None = None
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _orphan_timer: asyncio.TimerHandle | None = None

    def emit(self, name: str, payload: BaseModel) -> None:
        if self.finished:
            return
        self.events.append(Event(len(self.events) + 1, name, payload.model_dump_json()))
        self._notify()

    def finish(self) -> None:
        if not self.finished:
            self.finished = True
            self.finished_at = time.monotonic()
            self._notify()

    def _notify(self) -> None:
        old, self._changed = self._changed, asyncio.Event()
        old.set()

    @property
    def ended(self) -> bool:
        return bool(self.events) and self.events[-1].name in TERMINAL


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


class JobManager:
    def __init__(
        self,
        *,
        max_waiting: int | None = None,
        keep_seconds: float | None = None,
        orphan_grace: float | None = None,
        delivered_grace: float | None = None,
    ) -> None:
        env = _float_env
        self.max_waiting = (
            max_waiting if max_waiting is not None else int(env("BRIEFLINT_MAX_WAITING_CHECKS", 3))
        )
        self.keep_seconds = (
            keep_seconds if keep_seconds is not None else env("BRIEFLINT_EVENTS_KEEP_SECONDS", 120)
        )
        self.orphan_grace = (
            orphan_grace if orphan_grace is not None else env("BRIEFLINT_ORPHAN_GRACE_SECONDS", 30)
        )
        self.delivered_grace = (
            delivered_grace
            if delivered_grace is not None
            else env("BRIEFLINT_DELIVERED_GRACE_SECONDS", 10)
        )
        self.jobs: dict[str, Job] = {}

    # --- lifecycle ---------------------------------------------------------------------

    def active(self) -> int:
        return sum(1 for j in self.jobs.values() if not j.finished)

    def has_room(self) -> bool:
        """One running plus `max_waiting` queued (D38 item 4)."""
        self._purge()
        return self.active() < 1 + self.max_waiting

    def start(self, job: Job, run: Coroutine[Any, Any, None]) -> Job:
        check_id = job.check_id
        self.jobs[check_id] = job

        async def runner() -> None:
            try:
                await run
            finally:
                job.finish()
                self._cancel_orphan_timer(job)
                self._drop_later(check_id, self.keep_seconds)

        job.task = asyncio.create_task(runner())
        self._arm_orphan_timer(job)  # cancelled if nobody connects in time
        return job

    def _drop_later(self, check_id: str, seconds: float) -> None:
        job = self.jobs.get(check_id)
        if job is None:
            return
        if seconds <= 0:
            self.jobs.pop(check_id, None)
            return

        def drop() -> None:
            if self.jobs.get(check_id) is job:
                self.jobs.pop(check_id, None)

        asyncio.get_running_loop().call_later(seconds, drop)

    def get(self, check_id: str) -> Job | None:
        self._purge()
        return self.jobs.get(check_id)

    def _purge(self) -> None:
        now = time.monotonic()
        for cid, j in list(self.jobs.items()):
            if j.finished and now - j.finished_at > self.keep_seconds:
                self.jobs.pop(cid, None)

    async def aclose(self) -> None:
        tasks = [j.task for j in self.jobs.values() if j.task and not j.task.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- orphans -----------------------------------------------------------------------

    def _arm_orphan_timer(self, job: Job) -> None:
        self._cancel_orphan_timer(job)
        if job.finished:
            return
        job._orphan_timer = asyncio.get_running_loop().call_later(
            self.orphan_grace, self._cancel_if_orphaned, job
        )

    @staticmethod
    def _cancel_orphan_timer(job: Job) -> None:
        if job._orphan_timer is not None:
            job._orphan_timer.cancel()
            job._orphan_timer = None

    def _cancel_if_orphaned(self, job: Job) -> None:
        job._orphan_timer = None
        if job.listeners == 0 and not job.finished and job.task is not None:
            log.info("%s: no one listening; check stopped", job.check_id)
            job.task.cancel()

    # --- streaming ---------------------------------------------------------------------

    async def stream(self, job: Job, last_id: int = 0) -> AsyncIterator[Event]:
        """Events after `last_id`, then each new one, until the terminal event has been sent."""
        job.listeners += 1
        self._cancel_orphan_timer(job)
        sent_terminal = False
        try:
            pos = max(0, last_id)
            while True:
                changed = job._changed
                while pos < len(job.events):
                    event = job.events[pos]
                    pos += 1
                    yield event
                    if event.name in TERMINAL:
                        sent_terminal = True
                        return
                if job.finished:
                    return  # finished without a terminal event (cannot happen; be safe)
                await changed.wait()
        finally:
            job.listeners -= 1
            if sent_terminal:  # D38 item 3: delivered, so delete (after a short grace)
                self._drop_later(job.check_id, self.delivered_grace)
            elif job.listeners == 0:
                self._arm_orphan_timer(job)
