"""FastAPI app (SPEC §6, DECISIONS D12, D38).

`POST /v1/checks` starts a check and answers 202; `GET /v1/checks/{id}/events` streams its
results (SSE). `GET /health`, `GET /v1/health`, `GET /v1/budget`.
Document text is processed in memory and never logged or stored: logs carry ids, counts and
timings only. Errors are logged as exception type and stack frames, never the message.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from fastapi import APIRouter, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from brieflint import __version__, cli
from brieflint.cache import Cache, open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.evidence import strip_unverified
from brieflint.extract import Document, extract_document
from brieflint.jobs import Job, JobManager
from brieflint.llm import quiet_llm_logging
from brieflint.models import (
    MAX_REQUEST_CHARS,
    BudgetEvent,
    CheckAccepted,
    CheckRequest,
    CitationResult,
    ErrorEvent,
    Health,
    Paragraph,
    ProgressEvent,
    ProgressStage,
)
from brieflint.models import Budget as BudgetStatus
from brieflint.nli import NLI, get_nli
from brieflint.pipeline import run_check
from brieflint.ratelimit import Budget, LimitConfig
from brieflint.verdict import summarize

log = logging.getLogger(__name__)

DEFAULT_CORS_ORIGINS = ("https://localhost:3000",)


@dataclass
class Services:
    """Long-lived objects shared by every request: one rate budget, one cache."""

    cache: Cache
    cl: CourtListener | None
    nli: NLI | None = None  # loaded once at startup (D24)
    # One check at a time: keeps the shared CourtListener budget and the SQLite cache simple.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    jobs: JobManager = field(default_factory=JobManager)

    async def aclose(self) -> None:
        await self.jobs.aclose()
        await self.cache.close()
        if self.cl is not None:
            log.info(self.cl.stats_line())
            await self.cl.aclose()


def build_services() -> Services:
    token = os.environ.get("COURTLISTENER_TOKEN", "").strip()
    cl = None
    if token:
        base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
        cl = CourtListener(token, Budget(LimitConfig.from_env()), base_url=base_url)
    else:
        log.warning("COURTLISTENER_TOKEN is not set: citations will come back unverifiable")
    return Services(cache=open_cache(), cl=cl, nli=get_nli())


def cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ORIGINS", "")
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


class EnvCORSMiddleware:
    """CORSMiddleware whose allow-list is read from the env on the first HTTP request, i.e. after
    the lifespan has loaded .env (the middleware stack itself is built before that)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._inner: CORSMiddleware | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if self._inner is None:
            self._inner = CORSMiddleware(
                self.app,
                allow_origins=cors_origins(),
                allow_methods=["GET", "POST"],
                # Last-Event-ID: a reconnecting stream resumes where it stopped (D38 item 3).
                allow_headers=["Content-Type", "Last-Event-ID"],
                max_age=600,
            )
        await self._inner(scope, receive, send)


SERVER_ERROR = "Something went wrong on the server. Try again."
CHECK_FAILED = "Something went wrong while checking. Try again."
CHECK_STOPPED = "The check was stopped because no one was waiting for it. Run it again."
BUSY = "Brieflint is busy. Try again in a minute."
EXPIRED = "This check has finished or expired. Run the check again."
PING_SECONDS = 15


def safe_exception_line(exc: BaseException) -> str:
    """The exception's type and stack frames (file, line, function), never its message, args or
    locals: those can hold document text (SPEC §10). Chained causes are named by type only."""
    frames = [
        f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}"
        for f in traceback.extract_tb(exc.__traceback__)
    ]
    causes = []
    cur = exc.__cause__ or exc.__context__
    while cur is not None and len(causes) < 5:
        causes.append(type(cur).__name__)
        cur = cur.__cause__ or cur.__context__
    line = f"{type(exc).__name__} at {' > '.join(frames) or '?'}"
    return line + (f" (caused by {' < '.join(causes)})" if causes else "")


class SafeErrorsMiddleware:
    """Catches every unhandled exception before Starlette or uvicorn can log it (they print the
    message, which may quote request text). Logs `safe_exception_line` and answers 500 with a
    plain-English message, if the response hasn't started yet."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:  # noqa: BLE001 - the whole point is to catch everything
            log.error("unhandled error on %s: %s", scope.get("path", "?"), safe_exception_line(exc))
            if not started:
                await _error(500, SERVER_ERROR)(scope, receive, send)


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 without FastAPI's default `input` echo (it would send document text back and into any
    proxy log). Only the field paths are named."""
    fields = sorted(
        {".".join(str(x) for x in e.get("loc", ()) if x != "body") for e in exc.errors()}
    )
    where = f" ({', '.join(f for f in fields if f)})" if any(fields) else ""
    return _error(422, f"The request isn't in the expected format{where}.")


def max_request_chars() -> int:
    raw = os.environ.get("MAX_REQUEST_CHARS", "").strip()
    return int(raw) if raw.isdigit() else MAX_REQUEST_CHARS


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content=ErrorEvent(message=message).model_dump())


async def health() -> Health:
    return Health(version=__version__)


def courtlistener_remaining(services: Services) -> int | None:
    return services.cl.budget.remaining_requests() if services.cl is not None else None


async def budget(request: Request) -> BudgetStatus:
    services: Services = request.app.state.services
    remaining = courtlistener_remaining(services)
    return BudgetStatus(courtlistener_remaining=remaining, degraded=remaining == 0)


class _JobEvents:
    """PipelineEvents sink: forwards progress and finished citations to the job."""

    def __init__(self, job: Job) -> None:
        self.job = job

    def progress(self, stage: ProgressStage, done: int, total: int) -> None:
        self.job.emit("progress", ProgressEvent(done=done, total=total, stage=stage))

    def citation(self, result: CitationResult) -> None:
        strip_unverified([result])  # D25 item 5: no unverified snippet leaves the server
        self.job.emit("citation", result)


async def _run_job(
    job: Job, services: Services, paragraphs: list[Paragraph], doc: Document, body: CheckRequest
) -> None:
    """The check behind one job. Every outcome ends in exactly one `done` or `error` event."""
    started = time.perf_counter()
    total_chars = sum(len(p.text) for p in paragraphs)
    try:
        if services.lock.locked():
            job.emit("progress", ProgressEvent(done=0, total=job.citation_count, stage="queued"))
        async with services.lock:
            run = await run_check(
                paragraphs,
                cl=services.cl,
                cache=services.cache,
                depth=body.options.depth,
                # D25: enforced here, on the server. The pipeline makes no LLM call when set.
                privacy_mode=body.options.privacy_mode,
                nli=services.nli,
                events=_JobEvents(job),
                extracted=doc,
            )
        strip_unverified(run.results)
        summary = summarize(
            run.results,
            footnotes_checked=any(p.location == "footnote" for p in paragraphs),
            quotes_over_limit=run.quotes_over_limit,
            propositions_over_limit=run.propositions_over_limit,
        )
        if run.budget_degraded:
            remaining = courtlistener_remaining(services)
            job.emit("budget", BudgetEvent(courtlistener_remaining=remaining, degraded=True))
        job.emit("done", summary)
    except asyncio.CancelledError:
        log.info("%s: stopped after %.2fs", job.check_id, time.perf_counter() - started)
        job.emit("error", ErrorEvent(message=CHECK_STOPPED))
        raise
    except Exception as exc:  # noqa: BLE001 - one plain error event, never the message
        log.error("%s: check failed: %s", job.check_id, safe_exception_line(exc))
        job.emit("error", ErrorEvent(message=CHECK_FAILED))
        return
    log.info(
        "%s: %d paragraphs, %d chars, %d citations (%d problem, %d warning, %d unverifiable, "
        "%d verified, %d not checked), %d lookups, %d cache hits, %d quotes, "
        "%d opinion requests, %d quotes over limit, %d propositions (%d over limit, stages %s, "
        "%d LLM calls, %d downgrades), privacy=%s, %.2fs",
        job.check_id,
        len(paragraphs),
        total_chars,
        summary.citations,
        summary.problems,
        summary.warnings,
        summary.unverifiable,
        summary.verified,
        summary.not_checked,
        run.lookups_requested,
        run.cache_hits,
        run.quotes_checked,
        run.opinion_requests,
        run.quotes_over_limit,
        run.propositions_checked,
        run.propositions_over_limit,
        run.stages,
        sum(run.llm_calls.values()),
        sum(run.llm_downgrades.values()),
        body.options.privacy_mode,
        time.perf_counter() - started,
    )


async def create_check(body: CheckRequest, request: Request) -> JSONResponse:
    total_chars = sum(len(p.text) for p in body.paragraphs)
    if total_chars > max_request_chars():
        return _error(
            413,
            f"This document is too long to check at once ({total_chars:,} characters; the "
            f"limit is {max_request_chars():,}). Check it in parts.",
        )
    ids = [p.id for p in body.paragraphs]
    if len(set(ids)) != len(ids):
        return _error(422, "Each paragraph needs a unique id.")

    services: Services = request.app.state.services
    if not services.jobs.has_room():
        return _error(503, BUSY)
    # Extraction is CPU work: off the event loop, so open streams keep flowing.
    doc = await asyncio.to_thread(extract_document, body.paragraphs)
    if not services.jobs.has_room():
        return _error(503, BUSY)
    check_id = f"chk_{secrets.token_hex(8)}"
    job = Job(check_id, len(doc.citations))
    services.jobs.start(job, _run_job(job, services, body.paragraphs, doc, body))
    accepted = CheckAccepted(check_id=check_id, citation_count=job.citation_count)
    return JSONResponse(status_code=202, content=accepted.model_dump())


async def check_events(
    check_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> EventSourceResponse | JSONResponse:
    services: Services = request.app.state.services
    job = services.jobs.get(check_id)
    if job is None:
        return _error(404, EXPIRED)
    last = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def events() -> AsyncIterator[ServerSentEvent]:
        try:
            async for e in services.jobs.stream(job, last):
                yield ServerSentEvent(data=e.data, event=e.name, id=str(e.id))
        except Exception as exc:  # noqa: BLE001 - after the response started: no 500 possible
            log.error("%s: stream failed: %s", check_id, safe_exception_line(exc))
            yield ServerSentEvent(
                data=ErrorEvent(message=CHECK_FAILED).model_dump_json(), event="error"
            )

    return EventSourceResponse(
        events(),
        ping=PING_SECONDS,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def create_app(services: Services | None = None) -> FastAPI:
    """`services` is for tests; by default they are built from the environment at startup."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = services is None
        quiet_llm_logging()
        if owned:
            cli.load_env()
            app.state.services = build_services()
        else:
            app.state.services = services
        try:
            yield
        finally:
            if owned:
                await app.state.services.aclose()

    app = FastAPI(title="Brieflint", version=__version__, lifespan=lifespan)
    if services is not None:  # usable without running the lifespan (e.g. ASGITransport)
        app.state.services = services
    app.add_exception_handler(RequestValidationError, validation_error)
    # Added first, so it sits inside CORS: error responses still carry CORS headers.
    app.add_middleware(SafeErrorsMiddleware)
    app.add_middleware(EnvCORSMiddleware)
    # /health stays at the root for the container health check; /v1/health is SPEC §6.
    app.add_api_route("/health", health, methods=["GET"])
    v1 = APIRouter(prefix="/v1")
    v1.add_api_route("/health", health, methods=["GET"])
    v1.add_api_route("/budget", budget, methods=["GET"])
    v1.add_api_route(
        "/checks", create_check, methods=["POST"], status_code=202, response_model=CheckAccepted
    )
    v1.add_api_route(
        "/checks/{check_id}/events", check_events, methods=["GET"], response_model=None
    )
    app.include_router(v1)
    return app


app = create_app()
