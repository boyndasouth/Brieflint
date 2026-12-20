"""SSE transport (DECISIONS D38): errors after the stream started, client disconnects, resuming
with Last-Event-ID, the queue cap and job expiry. Recorded CourtListener responses only.

The disconnect and resume tests run a real uvicorn server on 127.0.0.1: Starlette's TestClient
can't drop a connection mid-stream.
"""

import asyncio
import contextlib
import logging

import httpx
import pytest
import respx
import uvicorn
from conftest import (
    FIXTURES,
    collect,
    mock_recorded_lookup,
    mock_recorded_opinions,
    parse_sse,
    stream_check,
)
from fastapi.testclient import TestClient

from brieflint.api import BUSY, CHECK_FAILED, CHECK_STOPPED, EXPIRED, create_app
from brieflint.extract import paragraphs_from_text
from brieflint.jobs import Job, JobManager
from brieflint.models import ErrorEvent, ProgressEvent

SENTINEL = "ZQX-SENTINEL-4410 privileged strategy memo"


@pytest.fixture
def with_token(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")


@pytest.fixture
def all_logs(caplog):
    caplog.set_level(logging.DEBUG)
    for name in ("brieflint", "uvicorn", "uvicorn.error", "sse_starlette", "httpx"):
        caplog.set_level(logging.DEBUG, logger=name)
    return caplog


def _body(*extra: str) -> dict:
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    paragraphs = [p.model_dump() for p in paragraphs_from_text(text)]
    for i, t in enumerate(extra):
        paragraphs.append({"id": f"x{i}", "text": t, "location": "body"})
    return {"paragraphs": paragraphs, "options": {"depth": "fast"}}


# --- errors after the response started -------------------------------------------------------


def test_mid_stream_exception_sends_plain_error(with_token, all_logs, capfd, monkeypatch):
    """C3 raises (message quoting the brief) after citations were already streamed: one plain
    `error` event ends the stream, the log has type + frames only, and the lock is released."""

    def boom(text, *args, **kwargs):
        raise RuntimeError(f"bad quote {text} {SENTINEL}")

    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            with monkeypatch.context() as m:
                m.setattr("brieflint.quotes.check_quote", boom)
                _, events = stream_check(client, _body(SENTINEL))
            got = collect(events)
            assert "citation" in got["names"]  # the stream had started
            assert got["names"][-1] == "error" and got["summary"] is None
            assert got["error"] == {"message": CHECK_FAILED}
            assert not client.app.state.services.lock.locked()
            _, again = stream_check(client, _body())  # the next check runs normally
            assert collect(again)["summary"] is not None
    out, err = capfd.readouterr()
    assert "RuntimeError at" in all_logs.text
    for text in (all_logs.text, out, err, str(events)):
        assert "ZQX-SENTINEL" not in text


def test_stream_generator_failure_sends_plain_error(with_token, all_logs, monkeypatch):
    """An exception inside the stream itself (not the check) still ends in a plain error."""

    async def broken(self, job, last_id=0):
        yield job.events[0] if job.events else None
        raise ValueError(SENTINEL)

    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            r = client.post("/v1/checks", json=_body())
            check_id = r.json()["check_id"]
            monkeypatch.setattr(JobManager, "stream", broken)
            with client.stream("GET", f"/v1/checks/{check_id}/events") as s:
                events = parse_sse("".join(s.iter_text()))
    assert events[-1][:2] == ("error", {"message": CHECK_FAILED})
    assert "ValueError at" in all_logs.text and "ZQX-SENTINEL" not in all_logs.text


# --- expiry, queue, validation ---------------------------------------------------------------


def test_unknown_and_delivered_checks_are_404(with_token, monkeypatch):
    monkeypatch.setenv("BRIEFLINT_DELIVERED_GRACE_SECONDS", "0")
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            assert client.get("/v1/checks/chk_nope/events").json() == {"message": EXPIRED}
            accepted, events = stream_check(client, _body())
            assert collect(events)["summary"] is not None
            # D38 item 3: deleted once `done` was delivered.
            r = client.get(f"/v1/checks/{accepted['check_id']}/events")
    assert r.status_code == 404


def test_queue_full_is_503(with_token):
    with TestClient(create_app()) as client:
        client.app.state.services.jobs.max_waiting = -1  # no room at all
        r = client.post("/v1/checks", json=_body())
    assert r.status_code == 503 and r.json() == {"message": BUSY}


def test_post_answers_202_with_citation_count(with_token):
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            accepted, events = stream_check(client, _body())
    assert accepted["citation_count"] == len(collect(events)["citations"]) > 0


# --- JobManager on its own -------------------------------------------------------------------


async def _forever() -> None:
    await asyncio.Event().wait()


async def test_room_is_one_running_plus_waiting():
    jobs = JobManager(max_waiting=3, keep_seconds=60, orphan_grace=60)
    for i in range(4):
        assert jobs.has_room()
        jobs.start(Job(f"j{i}", 0), _forever())
    assert not jobs.has_room()
    await asyncio.sleep(0)  # let the tasks start before closing
    await jobs.aclose()


async def test_orphaned_job_is_cancelled():
    jobs = JobManager(max_waiting=3, keep_seconds=60, orphan_grace=0.05)
    job = Job("j", 0)
    cancelled = asyncio.Event()

    async def run() -> None:
        try:
            await _forever()
        except asyncio.CancelledError:
            job.emit("error", ErrorEvent(message=CHECK_STOPPED))
            cancelled.set()
            raise

    jobs.start(job, run())
    await asyncio.wait_for(cancelled.wait(), 2)
    await asyncio.sleep(0)
    assert job.finished and job.events[-1].name == "error"


async def test_stream_resumes_after_last_event_id():
    jobs = JobManager(max_waiting=3, keep_seconds=60, orphan_grace=60, delivered_grace=0)
    job = Job("j", 3)
    go = asyncio.Event()

    async def run() -> None:
        for i in range(3):
            job.emit("progress", ProgressEvent(done=i, total=3))
        await go.wait()
        job.emit("done", ProgressEvent(done=3, total=3))

    jobs.start(job, run())
    await asyncio.sleep(0.01)
    seen = []
    async for e in jobs.stream(job, last_id=2):
        seen.append(e.id)
        if e.id == 3:
            go.set()
    assert seen == [3, 4]
    assert jobs.get("j") is None  # delivered, so deleted


# --- a real server: disconnect and resume ------------------------------------------------------


@contextlib.asynccontextmanager
async def _server(app):
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def _read_events(response: httpx.Response, n: int) -> list:
    """Read until `n` events have arrived."""
    buf = ""
    async for chunk in response.aiter_text():
        buf += chunk.replace("\r\n", "\n")
        events = parse_sse(buf.rsplit("\n\n", 1)[0] if "\n\n" in buf else "")
        if len(events) >= n:
            return events
    return parse_sse(buf)


@pytest.fixture
def blocked_fetch(monkeypatch):
    """Opinion loading waits until released, so a check is reliably 'mid-check'."""
    release = asyncio.Event()
    from brieflint import pipeline

    real = pipeline.load_opinions

    async def slow(*args, **kwargs):
        await release.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(pipeline, "load_opinions", slow)
    return release


async def test_disconnect_mid_check_stops_it_and_frees_the_lock(
    with_token, monkeypatch, all_logs, capfd, blocked_fetch, allow_loopback
):
    monkeypatch.setenv("BRIEFLINT_ORPHAN_GRACE_SECONDS", "0.1")
    app = create_app()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="127.0.0.1").pass_through()  # the test's own server
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        async with _server(app) as base, httpx.AsyncClient(base_url=base, timeout=10) as http:
            r = await http.post("/v1/checks", json=_body(SENTINEL))
            check_id = r.json()["check_id"]
            async with http.stream("GET", f"/v1/checks/{check_id}/events") as s:
                first = await _read_events(s, 1)
            assert first and first[0][0] == "progress"
            services = app.state.services
            for _ in range(200):  # the server notices, waits out the grace, cancels
                if services.jobs.get(check_id) is None or services.jobs.jobs[check_id].finished:
                    break
                await asyncio.sleep(0.02)
            job = services.jobs.jobs.get(check_id)
            assert job is not None and job.finished
            assert job.events[-1].name == "error"
            assert not services.lock.locked()

            blocked_fetch.set()  # the next check runs to the end
            r = await http.post("/v1/checks", json=_body())
            async with http.stream("GET", f"/v1/checks/{r.json()['check_id']}/events") as s:
                events = parse_sse((await s.aread()).decode())
    out, err = capfd.readouterr()
    assert "stopped after" in all_logs.text
    for text in (all_logs.text, out, err):
        assert "ZQX-SENTINEL" not in text
    assert events[-1][0] == "done"


@pytest.mark.parametrize("ping", ["15", "0.05"])
async def test_reconnect_with_last_event_id_resumes(
    ping, with_token, monkeypatch, blocked_fetch, allow_loopback
):
    """Resume after a drop; with fast heartbeats too (they carry no id and must not shift ids)."""
    monkeypatch.setenv("BRIEFLINT_ORPHAN_GRACE_SECONDS", "30")
    monkeypatch.setenv("BRIEFLINT_SSE_PING_SECONDS", ping)
    app = create_app()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="127.0.0.1").pass_through()  # the test's own server
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        async with _server(app) as base, httpx.AsyncClient(base_url=base, timeout=10) as http:
            r = await http.post("/v1/checks", json=_body())
            check_id = r.json()["check_id"]
            async with http.stream("GET", f"/v1/checks/{check_id}/events") as s:
                first = await _read_events(s, 2)
            last = first[-1][2]
            # Released only after the reconnect has been quiet for a while: heartbeats flow.
            asyncio.get_running_loop().call_later(0.4, blocked_fetch.set)
            headers = {"Last-Event-ID": str(last)}
            async with http.stream("GET", f"/v1/checks/{check_id}/events", headers=headers) as s:
                raw = (await s.aread()).decode()
            rest = parse_sse(raw)
    if ping == "0.05":
        assert raw.count(": ping") >= 2
    assert rest[0][2] == last + 1
    assert rest[-1][0] == "done"
    ids = [e[2] for e in first] + [e[2] for e in rest]
    assert ids == list(range(1, len(ids) + 1))  # nothing lost, nothing repeated


async def test_terminal_event_into_a_dead_connection_can_still_be_resumed():
    """A stream that 'sends' `done` to a connection the client already dropped must not delete
    the job at once: the client reconnects with Last-Event-ID and still gets `done`."""
    jobs = JobManager(max_waiting=3, keep_seconds=60, orphan_grace=60, delivered_grace=5)
    job = Job("j", 1)
    jobs.start(job, asyncio.sleep(0))
    await asyncio.sleep(0)  # let the task start
    job.emit("progress", ProgressEvent(done=0, total=1))
    job.emit("done", ProgressEvent(done=1, total=1))
    async for _ in jobs.stream(job):  # the stale stream drains everything, terminal included
        pass
    resumed = [e.name async for e in jobs.stream(job, last_id=1)]
    assert resumed == ["done"]
    await jobs.aclose()
