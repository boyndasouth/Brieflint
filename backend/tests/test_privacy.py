"""Privacy mode = zero LLM calls, enforced on the server (SPEC §10, DECISIONS D25 item 4).

Every LLM path is watched at its lowest level: LiteLLM's own `acompletion`/`completion`, and
Brieflint's `_litellm_complete`. Both providers are configured (Groq, plus the Gemini fallback
switched on), NLI is undecided on every claim (so each claim *would* go to the judge), and the
paths that retry or fall back are set up to fire if anything is called: a short 429 the gate
would wait out and retry, and a "busy" 429 that would move on to Gemini. The count must be 0.
"""

import litellm
import pytest
import respx
from conftest import (
    FIXTURES,
    collect,
    mock_recorded_lookup,
    mock_recorded_opinions,
    stream_check,
)
from fastapi.testclient import TestClient
from test_nli import StubNLI

from brieflint import llm
from brieflint.api import create_app
from brieflint.cache import SQLiteCache
from brieflint.extract import paragraphs_from_text
from brieflint.groq_gate import CheckGate, GroqDay
from brieflint.llm import PrivacyViolation
from brieflint.pipeline import run_check

STEMS = ["clean_excerpt", "altered_excerpt"]


@pytest.fixture
def every_provider(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("GROQ_API_KEY", "would-be-used")
    monkeypatch.setenv("GEMINI_API_KEY", "would-be-used")
    monkeypatch.setenv("GEMINI_FALLBACK", "true")
    assert [p for p, _ in llm.providers()] == ["groq", "gemini"]


class Spy:
    """Counts calls; behaves like a provider that rate-limits, so that a call, if one were ever
    made, would trigger the retry (short 429) and fallback (busy 429) paths."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, *args, **kwargs):
        self.calls += 1
        import httpx

        request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        retry = "1" if self.calls % 2 else "45"  # short (retry), then busy (fall back)
        response = httpx.Response(429, headers={"retry-after": retry}, request=request)
        raise litellm.RateLimitError("x", llm_provider="groq", model="m", response=response)

    def sync(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("sync LiteLLM call in privacy mode")


@pytest.fixture
def spies(monkeypatch):
    low, mid = Spy(), Spy()
    monkeypatch.setattr(litellm, "acompletion", low)
    monkeypatch.setattr(litellm, "completion", low.sync)
    monkeypatch.setattr("brieflint.llm._litellm_complete", mid)
    return low, mid


def _body(stem: str, privacy: bool) -> dict:
    text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
    return {
        "paragraphs": [p.model_dump() for p in paragraphs_from_text(text)],
        "options": {"depth": "full", "privacy_mode": privacy},
    }


@pytest.mark.parametrize("stem", STEMS)
def test_privacy_mode_makes_zero_llm_calls_through_the_api(
    stem, every_provider, spies, monkeypatch
):
    low, mid = spies
    nli = StubNLI()  # neutral everywhere: every claim would go on to the judge
    monkeypatch.setattr("brieflint.api.get_nli", lambda: nli)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            _, events = stream_check(client, _body(stem, privacy=True))
    got = collect(events)
    assert got["summary"] is not None and got["error"] is None
    assert nli.calls > 0  # C4 really ran (NLI only)
    assert low.calls == 0 and mid.calls == 0
    props = [f for c in got["citations"] for f in c["findings"] if f["check"] == "proposition"]
    assert props and all(f["stage"] != "llm" for f in props)
    assert got["budget"] is None  # privacy is not a budget event


def test_the_spies_would_have_seen_a_call(every_provider, spies, monkeypatch):
    """Control: the same request with privacy off does reach the (rate-limiting) provider, and
    both the retry and the fallback paths run. Otherwise the test above proves nothing."""
    low, mid = spies
    monkeypatch.setattr("brieflint.api.get_nli", lambda: StubNLI())
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "altered_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            stream_check(client, _body("altered_excerpt", privacy=False))
    assert mid.calls >= 3  # Groq, its short-429 retry, then the Gemini fallback


async def test_pipeline_privacy_with_a_gate_makes_zero_calls(every_provider, spies):
    """The pipeline on its own, given an LLM completion function and a budget gate: still 0."""
    low, mid = spies
    gate = CheckGate(GroqDay(SQLiteCache()), mid, privacy_mode=True)
    text = (FIXTURES / "altered_excerpt.txt").read_text(encoding="utf-8")
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "altered_excerpt")
        mock_recorded_opinions(router)
        from brieflint.courtlistener import CourtListener
        from brieflint.ratelimit import Budget, LimitConfig

        cl = CourtListener("t", Budget(LimitConfig(10000, 10000, 10000)))
        run = await run_check(
            paragraphs_from_text(text),
            cl=cl,
            cache=SQLiteCache(),
            privacy_mode=True,
            nli=StubNLI(),
            llm_complete=gate.complete,
            llm_gate=gate,
        )
        await cl.aclose()
    assert run.llm_calls == {} and low.calls == 0 and mid.calls == 0
    assert run.propositions_checked > 0


async def test_gate_refuses_any_attempt_in_privacy_mode(spies):
    """Second guard: even if something called the gate directly, nothing goes out."""
    _, mid = spies
    gate = CheckGate(GroqDay(SQLiteCache()), mid, privacy_mode=True)
    for model in ("groq/openai/gpt-oss-120b", "gemini/x"):
        with pytest.raises(PrivacyViolation):
            await gate.complete(model, [], {})
    assert mid.calls == 0
