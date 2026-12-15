"""Citation Lookup client behaviour.

Throttling and error paths can't be recorded on demand, so these use small synthetic responses
shaped like the documented examples (wiki.free.law, Citation Lookup API). End-to-end fixture
tests replay real recorded responses (test_fixtures_e2e.py).
"""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.ratelimit import Budget, LimitConfig, SlidingWindow

URL = f"{DEFAULT_BASE_URL}/citation-lookup/"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def make_client(clock: FakeClock, config: LimitConfig | None = None) -> CourtListener:
    budget = Budget(config or LimitConfig(), clock=clock, sleep=clock.sleep)
    return CourtListener(
        "test-token",
        budget,
        client=httpx.AsyncClient(),
        sleep=clock.sleep,
        rand=lambda: 0.5,
        now=lambda: NOW,
    )


def echo_rows(request: httpx.Request, status: int = 404) -> list[dict]:
    """One row per '; '-separated cite, with start_index like the real API."""
    text = parse_qs(request.content.decode())["text"][0]
    rows, pos = [], 0
    for cite in text.split("; "):
        rows.append(
            {
                "citation": cite,
                "normalized_citations": [cite],
                "start_index": pos,
                "end_index": pos + len(cite),
                "status": status,
                "error_message": "",
                "clusters": [],
            }
        )
        pos += len(cite) + 2
    return rows


@respx.mock
async def test_sends_only_citation_strings_with_token():
    route = respx.post(URL).mock(side_effect=lambda r: httpx.Response(200, json=echo_rows(r)))
    cl = make_client(FakeClock())
    out = await cl.lookup_citations(["925 F.3d 1339", "174 F.3d 366", "925 F.3d 1339"])
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Token test-token"
    assert parse_qs(req.content.decode())["text"] == ["925 F.3d 1339; 174 F.3d 366"]
    assert {k: (r.outcome, r.status) for k, r in out.items()} == {
        "925 F.3d 1339": ("ok", 404),
        "174 F.3d 366": ("ok", 404),
    }


@respx.mock
async def test_chunks_to_citation_throttle_and_waits_between_chunks():
    route = respx.post(URL).mock(side_effect=lambda r: httpx.Response(200, json=echo_rows(r)))
    clock = FakeClock()
    cl = make_client(clock)
    keys = [f"{i} F.3d 1" for i in range(1, 131)]
    out = await cl.lookup_citations(keys)
    sizes = [len(parse_qs(c.request.content.decode())["text"][0].split("; ")) for c in route.calls]
    assert sizes == [60, 60, 10]
    assert len(out) == 130
    # Rolling 60-citation window: each later chunk waits for the previous chunk to expire.
    assert clock.slept == [pytest.approx(60), pytest.approx(60)]


@respx.mock
async def test_429_wait_until_then_success():
    wait_until = (NOW + timedelta(seconds=20)).isoformat()
    responses = iter(
        [
            httpx.Response(429, json={"wait_until": wait_until}),
            None,
        ]
    )

    def handler(request):
        r = next(responses)
        return r if r is not None else httpx.Response(200, json=echo_rows(request, 200))

    respx.post(URL).mock(side_effect=handler)
    clock = FakeClock()
    cl = make_client(clock)
    out = await cl.lookup_citations(["556 U.S. 662"])
    assert out["556 U.S. 662"].status == 200
    assert clock.slept == [pytest.approx(20)]


@respx.mock
async def test_429_retry_after_header_is_honoured():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=echo_rows(request, 200))

    respx.post(URL).mock(side_effect=handler)
    clock = FakeClock()
    out = await make_client(clock).lookup_citations(["556 U.S. 662"])
    assert out["556 U.S. 662"].outcome == "ok"
    assert clock.slept == [pytest.approx(7)]


@respx.mock
async def test_429_with_long_wait_degrades_to_budget():
    wait_until = (NOW + timedelta(hours=2)).isoformat()
    respx.post(URL).mock(return_value=httpx.Response(429, json={"wait_until": wait_until}))
    out = await make_client(FakeClock()).lookup_citations(["556 U.S. 662", "550 U.S. 544"])
    assert {r.outcome for r in out.values()} == {"budget"}


@respx.mock
async def test_5xx_retried_with_backoff():
    statuses = iter([503, 502])

    def handler(request):
        s = next(statuses, None)
        return httpx.Response(s) if s else httpx.Response(200, json=echo_rows(request, 200))

    route = respx.post(URL).mock(side_effect=handler)
    clock = FakeClock()
    out = await make_client(clock).lookup_citations(["556 U.S. 662"])
    assert out["556 U.S. 662"].outcome == "ok"
    assert route.call_count == 3
    assert clock.slept == [pytest.approx(1.0), pytest.approx(2.0)]  # base * 2^n * (0.5 + 0.5)


@respx.mock
async def test_transport_errors_retried_then_marked_error():
    route = respx.post(URL).mock(side_effect=httpx.ConnectError("boom"))
    out = await make_client(FakeClock()).lookup_citations(["556 U.S. 662"])
    assert out["556 U.S. 662"].outcome == "error"
    assert route.call_count == 4


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413])
@respx.mock
async def test_other_4xx_never_retried(status):
    route = respx.post(URL).mock(return_value=httpx.Response(status, json={}))
    out = await make_client(FakeClock()).lookup_citations(["556 U.S. 662"])
    assert route.call_count == 1
    assert out["556 U.S. 662"].outcome == "error"


@respx.mock
async def test_day_budget_exhausted_marks_rest_unverifiable():
    route = respx.post(URL).mock(side_effect=lambda r: httpx.Response(200, json=echo_rows(r)))
    cl = make_client(FakeClock(), LimitConfig(per_day=1, citations_per_minute=2))
    out = await cl.lookup_citations(["1 F.3d 1", "2 F.3d 2", "3 F.3d 3"])
    assert route.call_count == 1
    assert [out[k].outcome for k in ("1 F.3d 1", "2 F.3d 2", "3 F.3d 3")] == [
        "ok",
        "ok",
        "budget",
    ]


@respx.mock
async def test_per_citation_429_is_requeued_once():
    calls = []

    def handler(request):
        calls.append(1)
        rows = echo_rows(request, 200)
        if len(calls) == 1:
            rows[-1]["status"] = 429
            rows[-1]["error_message"] = "Too many citations requested."
        return httpx.Response(200, json=rows)

    respx.post(URL).mock(side_effect=handler)
    out = await make_client(FakeClock()).lookup_citations(["1 F.3d 1", "2 F.3d 2"])
    assert len(calls) == 2
    assert out["2 F.3d 2"].status == 200


@respx.mock
async def test_cite_courtlistener_did_not_parse_is_marked_unparsed():
    def handler(request):
        return httpx.Response(200, json=echo_rows(request, 200)[:1])

    respx.post(URL).mock(side_effect=handler)
    out = await make_client(FakeClock()).lookup_citations(["1 F.3d 1", "2013 IL App (1st) 1-U"])
    assert out["2013 IL App (1st) 1-U"].outcome == "unparsed"


# --- M3 live sample: 7 x 429 with a 0-1 s wait. Requests were counted from when they were
# reserved; CourtListener counts them when they arrive (later, especially the first request of
# a window, which also opens the connection). Now each attempt is counted from its response.

OPINIONS = f"{DEFAULT_BASE_URL}/opinions/"


class RollingServer:
    """Rejects a request with 429 if `limit` requests already arrived in the last `window` s.
    Each request takes `latency(n)` seconds to arrive and is answered immediately."""

    def __init__(self, clock: FakeClock, latency, limit: int = 5, window: float = 60.0):
        self.clock, self.latency, self.limit, self.window = clock, latency, limit, window
        self.arrivals: list[float] = []
        self.rejected = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.clock.t += self.latency(len(self.arrivals) + self.rejected)
        now = self.clock.t
        if sum(1 for a in self.arrivals if a > now - self.window) >= self.limit:
            self.rejected += 1
            return httpx.Response(429, headers={"Retry-After": "1"})
        self.arrivals.append(now)
        return httpx.Response(200, json={"results": [], "next": None})


@respx.mock
async def test_slow_first_request_does_not_cause_a_429():
    clock = FakeClock()
    # The first request of each run takes 1.5 s to arrive (connection setup); the rest 0.1 s.
    server = RollingServer(clock, lambda n: 1.5 if n == 0 else 0.1)
    respx.get(OPINIONS).mock(side_effect=server)
    cl = make_client(clock)
    for cid in range(1, 13):
        await cl.fetch_opinions(cid)
    assert server.rejected == 0 and cl.throttled == 0
    assert len(server.arrivals) == 12


def test_settle_restamps_and_keeps_window_order():
    clock = FakeClock()
    w = SlidingWindow(5, 60, clock)
    first = w.take(1)
    clock.t += 1
    w.take(1)
    clock.t += 1
    w.restamp(first)  # the first request's response came last
    clock.t = 61.5  # 60 s after the second, 59.5 s after the first's response
    assert w.used() == 1
