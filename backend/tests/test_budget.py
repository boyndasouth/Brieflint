"""Public budget (DECISIONS D39): per-IP limit, CourtListener reserve, Groq cap and 429 kinds,
GET /v1/budget, and the SSE heartbeat. Recorded responses and fakes only; no live calls."""

import asyncio
import json
import logging
from datetime import UTC, datetime

import httpx
import litellm
import pytest
import respx
from conftest import (
    FIXTURES,
    collect,
    mock_recorded_lookup,
    mock_recorded_opinions,
    parse_sse,
    recorded_llm,
    stream_check,
)
from fastapi.testclient import TestClient
from starlette.requests import Request
from test_nli import StubNLI

from brieflint import cli
from brieflint.api import DAY_LIMIT, create_app
from brieflint.cache import SQLiteCache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import paragraphs_from_text
from brieflint.groq_gate import (
    COUNTER,
    NOTE_BUSY,
    NOTE_DAILY,
    CheckGate,
    GroqDay,
    LLMUnavailable,
    classify_429,
)
from brieflint.nli import NLIScore
from brieflint.public import UNKNOWN, CLPublic, IPLimiter, client_ip
from brieflint.ratelimit import BUDGET_MESSAGE, Budget, LimitConfig

GROQ = "groq/openai/gpt-oss-120b"
IP_A, IP_B = "203.0.113.9", "198.51.100.23"


def _body(stem: str = "clean_excerpt", **options) -> dict:
    text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
    return {
        "paragraphs": [p.model_dump() for p in paragraphs_from_text(text)],
        "options": {"depth": "full", **options},
    }


def _request(headers: dict[str, str], peer: str = "10.0.0.1") -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1234)})


# --- client IP (D39 item 1) --------------------------------------------------------------------


def test_client_ip_is_the_rightmost_forwarded_entry():
    assert client_ip(_request({"X-Forwarded-For": f"{IP_B}, {IP_A}"})) == IP_A
    assert client_ip(_request({"X-Forwarded-For": IP_A})) == IP_A
    assert client_ip(_request({"X-Forwarded-For": "2001:db8::1"})) == "2001:db8::1"


@pytest.mark.parametrize("headers", [{}, {"X-Forwarded-For": "not-an-ip"}, {"X-Forwarded-For": ""}])
def test_missing_or_bad_client_ip_is_none(headers):
    assert client_ip(_request(headers)) is None


def test_client_ip_header_is_configurable(monkeypatch):
    monkeypatch.setenv("BRIEFLINT_CLIENT_IP_HEADER", "X-Real-IP")
    assert client_ip(_request({"X-Real-IP": IP_B, "X-Forwarded-For": IP_A})) == IP_B
    monkeypatch.setenv("BRIEFLINT_CLIENT_IP_HEADER", "-")
    assert client_ip(_request({"X-Forwarded-For": IP_A}, peer=IP_B)) == IP_B


def test_ip_hash_salt_rotates_daily_and_unknown_is_one_bucket():
    now = [datetime(2026, 12, 20, 23, 0, tzinfo=UTC).timestamp()]
    limiter = IPLimiter(limit=2, clock=lambda: now[0])
    k1 = limiter.key(IP_A)
    assert k1 == limiter.key(IP_A) and k1 != limiter.key(IP_B)
    assert IP_A not in k1 and limiter.key(None) == UNKNOWN
    limiter.record(UNKNOWN)
    limiter.record(UNKNOWN)
    assert limiter.left(UNKNOWN) == 0 and limiter.unknown_today == 2
    now[0] += 2 * 3600  # the next UTC day: new salt
    assert limiter.key(IP_A) != k1
    assert limiter.unknown_today == 0


# --- per-IP limit through the API --------------------------------------------------------------


def _post(client, ip: str | None, body: dict) -> httpx.Response:
    headers = {"X-Forwarded-For": ip} if ip else {}
    return client.post("/v1/checks", json=body, headers=headers)


def test_per_ip_limit_and_forged_left_entries(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("PER_IP_CHECKS_PER_HOUR", "2")
    body = {"paragraphs": [{"id": "p1", "text": "No citations here."}]}
    with TestClient(create_app()) as client:
        assert _post(client, IP_A, body).status_code == 202
        assert _post(client, IP_A, body).status_code == 202
        r = _post(client, IP_A, body)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        assert "checks in the last hour" in r.json()["message"]
        # A client can't escape by adding addresses on the left: the proxy's entry wins.
        assert _post(client, f"{IP_B}, {IP_A}", body).status_code == 429
        assert _post(client, IP_B, body).status_code == 202  # a different client
    for ip in (IP_A, IP_B):
        assert ip not in caplog.text  # IPs are never logged


def test_no_client_ip_shares_one_bucket_and_is_counted(monkeypatch):
    monkeypatch.setenv("PER_IP_CHECKS_PER_HOUR", "1")
    body = {"paragraphs": [{"id": "p1", "text": "No citations here."}]}
    with TestClient(create_app()) as client:
        assert _post(client, None, body).status_code == 202
        assert _post(client, "garbage", body).status_code == 429  # same "unknown" bucket
        b = client.get("/v1/budget").json()
    assert b["checks_without_client_ip_today"] == 1
    assert b["checks_left_this_hour"] == 0


def test_budget_endpoint_shows_only_public_fields(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("CL_OWNER_RESERVE", "25")
    with TestClient(create_app()) as client:
        b = client.get("/v1/budget", headers={"X-Forwarded-For": IP_A}).json()
    assert set(b) == {
        "degraded",
        "checking_available",
        "ai_review_available",
        "checks_left_this_hour",
        "checks_without_client_ip_today",
    }
    assert b["checking_available"] is True and b["checks_left_this_hour"] == 1000
    assert b["ai_review_available"] is False  # no Groq key configured
    assert "25" not in json.dumps(b)  # the reserve size is not shown


# --- CourtListener reserve (D39 item 2) --------------------------------------------------------


def test_no_check_starts_when_only_the_reserve_is_left(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("CL_LIMIT_PER_DAY", "25")
    monkeypatch.setenv("CL_OWNER_RESERVE", "25")
    with TestClient(create_app()) as client:
        r = client.post("/v1/checks", json=_body())
        b = client.get("/v1/budget").json()
    assert r.status_code == 503 and r.json() == {"message": DAY_LIMIT}
    assert b["checking_available"] is False and b["degraded"] is True


def test_reserve_reached_mid_check(monkeypatch):
    """One request above the reserve: the lookup runs (C1/C2 finish for every cite), the opinion
    fetches don't (C3 "Checking limit reached"), and a budget event says so."""
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("CL_LIMIT_PER_DAY", "26")
    monkeypatch.setenv("CL_OWNER_RESERVE", "25")
    with respx.mock(assert_all_called=False) as router:
        lookup = mock_recorded_lookup(router, "clean_excerpt")
        opinions = mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            _, events = stream_check(client, _body(depth="fast"))
    got = collect(events)
    assert lookup.call_count == 1 and opinions.call_count == 0
    assert got["summary"]["quotes_over_limit"] > 0
    assert got["budget"] == {
        "degraded": True,
        "checking_available": False,
        "ai_review_available": True,
    }
    findings = [f for c in got["citations"] for f in c["findings"]]
    assert any(f["check"] == "existence" and f["status"] == "pass" for f in findings)
    assert any(f["check"] == "quote" and f["summary"] == BUDGET_MESSAGE for f in findings)
    assert got["names"][-1] == "done"


async def test_usage_sync_follows_courtlistener_and_tolerates_failure():
    budget = Budget(LimitConfig(per_minute=100, per_hour=1000, per_day=125))
    cl = CourtListener("t", budget)
    pub = CLPublic(cl, reserve=25, sync_every_s=60, clock=lambda: 0.0)
    rows = [{"scope": "user", "window_seconds": 86400, "remaining": 30, "limit": 125}]
    with respx.mock() as router:
        route = router.get(f"{DEFAULT_BASE_URL}/api-usage/").mock(
            return_value=httpx.Response(200, json={"current_usage": rows})
        )
        await pub.refresh()
        await pub.refresh()  # within the interval: no second request
    assert route.call_count == 1 and pub.public_left() == 5
    pub2 = CLPublic(cl, reserve=25, sync_every_s=60, clock=lambda: 0.0)
    with respx.mock() as router:
        router.get(f"{DEFAULT_BASE_URL}/api-usage/").mock(return_value=httpx.Response(500))
        await pub2.refresh()
    assert pub2.sync_failures == 1 and pub2.public_left() == 5  # local count kept
    await cl.aclose()


# --- Groq 429 kinds and the gate (D39 item 3) ---------------------------------------------------


def _rate_limit(headers: dict[str, str]) -> litellm.RateLimitError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, headers=headers, request=request)
    return litellm.RateLimitError(
        "rate limited", llm_provider="groq", model=GROQ, response=response
    )


@pytest.mark.parametrize(
    ("headers", "kind"),
    [
        ({"retry-after": "2"}, "short"),
        ({"retry-after": "20"}, "short"),
        ({"retry-after": "35"}, "busy"),
        ({}, "busy"),
        ({"retry-after": "4000"}, "daily"),
        ({"retry-after": "2", "x-ratelimit-remaining-requests": "0"}, "daily"),
    ],
)
def test_classify_429(headers, kind):
    got = classify_429(_rate_limit(headers), short_max_s=20)
    assert got is not None and got[0] == kind


def test_classify_ignores_other_errors():
    assert classify_429(ValueError("x"), short_max_s=20) is None
    assert classify_429(litellm.Timeout("t", model=GROQ, llm_provider="groq"), 20) is None


class Script:
    """A fake completion function: each call takes the next item (an exception to raise, or a
    response dict to return)."""

    def __init__(self, *items):
        self.items = list(items)
        self.calls = 0

    async def __call__(self, model, msgs, fmt):
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


OK = {"choices": [{"message": {"content": "{}"}}], "usage": {}}


def _gate(script, cap: int = 80, sleeps: list | None = None, max_wait: float = 60) -> CheckGate:
    async def sleep(s):
        (sleeps if sleeps is not None else []).append(s)

    return CheckGate(
        GroqDay(SQLiteCache(), cap=cap),
        script,
        sleep=sleep,
        short_max_s=20,
        max_wait_per_check_s=max_wait,
    )


async def test_short_429_waits_once_then_retries():
    sleeps: list[float] = []
    script = Script(_rate_limit({"retry-after": "2"}), OK)
    gate = _gate(script, sleeps=sleeps)
    gate.begin_claim()
    assert await gate.complete(GROQ, [], {}) == OK
    assert sleeps == [2.0] and script.calls == 2 and gate.note() is None
    assert await gate.day.used() == 1 and not gate.out


async def test_second_short_429_on_one_claim_falls_back():
    script = Script(_rate_limit({"retry-after": "2"}), _rate_limit({"retry-after": "2"}), OK)
    gate = _gate(script)
    gate.begin_claim()
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert gate.note() == NOTE_BUSY and not gate.out
    gate.begin_claim()  # the next claim tries again
    assert await gate.complete(GROQ, [], {}) == OK


async def test_short_waits_stop_at_the_per_check_cap():
    """D39 amendment: at most GROQ_MAX_WAIT_PER_CHECK_SECONDS of short waits per check; after
    that, a short 429 sends the claim to NLI with the busy note (Groq isn't turned off)."""
    sleeps: list[float] = []
    short = {"retry-after": "15"}
    script = Script(
        _rate_limit(short),
        OK,  # claim 1: waits 15 (15 in total)
        _rate_limit(short),
        OK,  # claim 2: waits 15 (30)
        _rate_limit(short),  # claim 3: 30 + 15 > 40 -> no wait, busy
        OK,  # claim 4: no 429, still asks Groq
    )
    gate = _gate(script, sleeps=sleeps, max_wait=40)
    for _ in range(2):
        gate.begin_claim()
        assert await gate.complete(GROQ, [], {}) == OK
    gate.begin_claim()
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert gate.note() == NOTE_BUSY and not gate.out
    gate.begin_claim()
    assert await gate.complete(GROQ, [], {}) == OK
    assert sleeps == [15.0, 15.0] and gate.waited_s == 30.0


def test_wait_cap_is_configurable(monkeypatch):
    monkeypatch.setenv("GROQ_MAX_WAIT_PER_CHECK_SECONDS", "5")
    assert CheckGate(GroqDay(SQLiteCache())).max_wait_per_check_s == 5.0
    monkeypatch.delenv("GROQ_MAX_WAIT_PER_CHECK_SECONDS")
    assert CheckGate(GroqDay(SQLiteCache())).max_wait_per_check_s == 60.0


async def test_long_429_falls_back_for_this_claim_only():
    script = Script(_rate_limit({"retry-after": "45"}), OK)
    gate = _gate(script)
    gate.begin_claim()
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert gate.note() == NOTE_BUSY and not gate.out and script.calls == 1
    gate.begin_claim()
    assert await gate.complete(GROQ, [], {}) == OK and gate.note() is None


async def test_daily_429_turns_groq_off_for_the_check():
    script = Script(_rate_limit({"x-ratelimit-remaining-requests": "0", "retry-after": "3"}))
    gate = _gate(script)
    gate.begin_claim()
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert gate.out and gate.note() == NOTE_DAILY
    gate.begin_claim()
    assert gate.blocked() and gate.note() == NOTE_DAILY
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert script.calls == 1  # never asked again
    assert not await gate.day.available()


async def test_cap_reached_means_no_call():
    script = Script(OK)
    gate = _gate(script, cap=3)
    await gate.day.store.add_count(COUNTER, gate.day.day, 3)
    gate.begin_claim()
    with pytest.raises(LLMUnavailable):
        await gate.complete(GROQ, [], {})
    assert script.calls == 0 and gate.out and gate.note() == NOTE_DAILY


async def test_requests_left_header_zero_turns_groq_off():
    script = Script({**OK, "_ratelimit": {"x-ratelimit-remaining-requests": "0"}})
    gate = _gate(script)
    gate.begin_claim()
    await gate.complete(GROQ, [], {})
    assert gate.out


async def test_other_providers_are_not_gated():
    script = Script(OK)
    gate = _gate(script, cap=0)
    assert await gate.complete("gemini/x", [], {}) == OK


# --- Groq budget through the API: same as privacy mode when Groq is out ------------------------


@pytest.fixture
def c4_env(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("GROQ_API_KEY", "replay")
    # Contradiction scores everywhere: the NLI-only fallback has something to say (a warning at
    # most, D22) rather than "uncertain".
    nli = StubNLI({"": NLIScore(0.05, 0.05, 0.9)})
    monkeypatch.setattr("brieflint.api.get_nli", lambda: nli)


def _run(stem: str, complete, *, privacy: bool = False, prefill: int = 0, cap: str = "80"):
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            services = client.app.state.services
            services.llm_complete = complete
            services.groq_day.cap = int(cap)
            if prefill:
                client.portal.call(
                    services.cache.add_count, COUNTER, services.groq_day.day, prefill
                )
            _, events = stream_check(client, _body(stem, privacy_mode=privacy))
    return collect(events)


def _verdicts(got: dict) -> dict[str, str]:
    return {c["id"]: c["verdict"] for c in got["citations"]}


def _props(got: dict) -> list[dict]:
    return [f for c in got["citations"] for f in c["findings"] if f["check"] == "proposition"]


@pytest.mark.parametrize("stem", ["altered_excerpt"])
def test_daily_limit_falls_back_to_nli_only(stem, c4_env):
    privacy = _run(stem, Script(), privacy=True)
    daily = Script(_rate_limit({"x-ratelimit-remaining-requests": "0"}))
    got = _run(stem, daily)
    assert daily.calls == 1
    assert _verdicts(got) == _verdicts(privacy)  # NLI only, exactly as in privacy mode
    assert all(f["stage"] != "llm" for f in _props(got))
    noted = [f for f in _props(got) if NOTE_DAILY in f["summary"]]
    assert noted
    # NLI alone never makes a problem (D22): a problem cite has its problem from another check.
    for c in got["citations"]:
        if c["verdict"] == "problem":
            assert any(f["check"] != "proposition" and f["status"] == "fail" for f in c["findings"])
    assert got["budget"] == {
        "degraded": True,
        "checking_available": True,
        "ai_review_available": False,
    }
    assert got["names"][-1] == "done"


def test_cap_reached_before_the_check(c4_env):
    privacy = _run("altered_excerpt", Script(), privacy=True)
    never = Script()
    got = _run("altered_excerpt", never, prefill=5, cap="5")
    assert never.calls == 0
    assert _verdicts(got) == _verdicts(privacy)
    assert got["budget"]["ai_review_available"] is False


def test_short_429_waits_and_still_gets_ai_review(c4_env):
    stem = "altered_excerpt"
    replay = recorded_llm(stem)
    first = [True]

    async def flaky(model, msgs, fmt):
        if first[0]:
            first[0] = False
            raise _rate_limit({"retry-after": "0.01"})
        return await replay(model, msgs, fmt)

    normal = _run(stem, recorded_llm(stem))
    got = _run(stem, flaky)
    assert got["citations"] == normal["citations"]  # the wait changed nothing
    assert got["budget"] is None  # nothing rationed
    assert all(
        NOTE_BUSY not in f["summary"] and NOTE_DAILY not in f["summary"] for f in _props(got)
    )
    assert any(f["stage"] == "llm" for f in _props(got))


def test_long_429_on_one_claim_only(c4_env):
    stem = "altered_excerpt"
    replay = recorded_llm(stem)
    first = [True]

    async def once(model, msgs, fmt):
        if first[0]:
            first[0] = False
            raise _rate_limit({"retry-after": "45"})
        return await replay(model, msgs, fmt)

    got = _run(stem, once)
    busy = [f for f in _props(got) if NOTE_BUSY in f["summary"]]
    assert len(busy) == 1 and busy[0]["stage"] != "llm"
    assert any(f["stage"] == "llm" for f in _props(got))
    assert got["budget"] is None  # AI review is still available


# --- SSE heartbeat -----------------------------------------------------------------------------


def test_heartbeats_do_not_change_the_stream(monkeypatch, capsys):
    """Heartbeats (comment lines) arrive during a slow stage; the stream still equals the CLI."""
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("BRIEFLINT_SSE_PING_SECONDS", "0.05")
    from brieflint import pipeline

    real = pipeline.load_opinions

    async def slow(*args, **kwargs):
        await asyncio.sleep(0.4)
        return await real(*args, **kwargs)

    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        code = cli.main(["check", str(FIXTURES / "clean_excerpt.txt"), "--json", "--no-cache"])
        expected = json.loads(capsys.readouterr().out)
        monkeypatch.setattr(pipeline, "load_opinions", slow)
        with TestClient(create_app()) as client:
            r = client.post("/v1/checks", json=_body())
            with client.stream("GET", f"/v1/checks/{r.json()['check_id']}/events") as s:
                raw = "".join(s.iter_text())
    assert code in (0, 1)
    assert raw.count(": ping") >= 2
    got = collect(parse_sse(raw), order=[c["id"] for c in expected["citations"]])
    assert got["citations"] == expected["citations"] and got["summary"] == expected["summary"]
