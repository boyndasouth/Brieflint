import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from brieflint.courtlistener import DEFAULT_BASE_URL

TESTS = Path(__file__).parent
FIXTURES = TESTS / "fixtures"
RECORDED = TESTS / "recorded"
LOOKUP_URL = f"{DEFAULT_BASE_URL}/citation-lookup/"
OPINIONS_URL = f"{DEFAULT_BASE_URL}/opinions/"


def recorded_opinions(cluster_id: int) -> dict:
    path = RECORDED / "opinions" / f"{cluster_id}.json"
    if not path.exists():
        pytest.skip(f"{path.name} not recorded yet: run scripts/record_opinions.py (see README)")
    return json.loads(path.read_text(encoding="utf-8"))


def mock_recorded_opinions(router: respx.MockRouter) -> respx.Route:
    """Replay recorded GET /opinions/?cluster=<id> responses; unrecorded clusters fail loudly."""

    def handler(request: httpx.Request) -> httpx.Response:
        cid = request.url.params.get("cluster")
        path = RECORDED / "opinions" / f"{cid}.json"
        if not cid or not path.exists():
            raise AssertionError(f"No recorded opinions for cluster {cid!r}")
        e = json.loads(path.read_text(encoding="utf-8"))
        return httpx.Response(e["status_code"], json=e["json"])

    return router.get(OPINIONS_URL).mock(side_effect=handler)


class LiveCallError(AssertionError):
    """A test tried to reach a live service."""


@pytest.fixture(autouse=True)
def _no_live_env(monkeypatch, tmp_path):
    """Tests never see real credentials or the user's cache, and never reach a live service."""
    for name in (
        "COURTLISTENER_TOKEN",
        "TURSO_DATABASE_URL",
        "TURSO_AUTH_TOKEN",
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "GEMINI_FALLBACK",
    ):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("BRIEFLINT_CACHE_DIR", str(tmp_path / "cache"))
    # Replayed responses: no reason to wait on the real per-minute limit (it made the CLI and API
    # fixture tests sleep for a minute). Rate-limit tests build their own LimitConfig.
    for name in ("CL_LIMIT_PER_MINUTE", "CL_LIMIT_PER_HOUR", "CL_LIMIT_PER_DAY"):
        monkeypatch.setenv(name, "10000")
    monkeypatch.setenv(
        "BRIEFLINT_NLI", "off"
    )  # CI never loads the model (D24); tests inject a stub
    monkeypatch.setattr("brieflint.cli.load_env", lambda: None)

    # Any HTTP request that respx doesn't intercept fails. respx patches over this inside each
    # `respx.mock` block; it only patches a method with the original name, hence the name.
    async def handle_async_request(self, request):
        raise LiveCallError(f"live HTTP call in a test: {request.url}")

    monkeypatch.setattr(
        "httpcore._async.connection_pool.AsyncConnectionPool.handle_async_request",
        handle_async_request,
    )

    # Any LLM call that a test didn't replace with recorded responses fails (D25, item 8).
    async def no_llm(*args, **kwargs):
        raise LiveCallError("live LLM call in a test")

    monkeypatch.setattr("brieflint.llm._litellm_complete", no_llm)


def recorded_exchanges(fixture_stem: str) -> list[dict]:
    path = RECORDED / f"{fixture_stem}.citation_lookup.json"
    if not path.exists():
        pytest.skip(f"{path.name} not recorded yet: run scripts/record_cl.py (see README)")
    return json.loads(path.read_text(encoding="utf-8"))["exchanges"]


def mock_recorded_lookup(router: respx.MockRouter, fixture_stem: str) -> respx.Route:
    """Replay recorded Citation Lookup responses, matched on the exact form text sent."""
    by_text = {e["request_text"]: e for e in recorded_exchanges(fixture_stem)}

    def handler(request: httpx.Request) -> httpx.Response:
        text = parse_qs(request.content.decode())["text"][0]
        if text not in by_text:
            raise AssertionError(f"No recorded response for lookup text {text!r}")
        e = by_text[text]
        headers = {"Retry-After": e["retry_after"]} if e.get("retry_after") else {}
        return httpx.Response(e["status_code"], json=e["json"], headers=headers)

    return router.post(LOOKUP_URL).mock(side_effect=handler)


def recorded_llm(*stems: str):
    """A `complete` that replays recorded judge responses (scripts/record_llm.py), matched on a
    hash of the prompt. If the judge prompt changed since recording (llm.PROMPT_VERSION), it
    falls back to the same claim and passages (user message) recorded with an older prompt,
    newest first. An unrecorded claim fails loudly. `.calls` lists (model, key) per call and
    `.versions` the prompt version of each replayed answer."""
    import hashlib

    def h(x) -> str:
        return hashlib.sha256(
            json.dumps(x, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    by_key: dict[str, dict] = {}
    by_user: dict[str, list[dict]] = {}
    for stem in stems:
        path = RECORDED / "llm" / f"{stem}.json"
        if not path.exists():
            pytest.skip(f"{path.name} not recorded yet: run scripts/record_llm.py (see README)")
        for e in json.loads(path.read_text(encoding="utf-8"))["exchanges"]:
            by_key[e["key"]] = e
            if e.get("user_key"):
                by_user.setdefault(e["user_key"], []).append(e)
    calls: list[tuple[str, str]] = []
    versions: list[str] = []

    async def complete(model, msgs, fmt):
        key = h(msgs)
        calls.append((model, key))
        e = by_key.get(key)
        if e is None:
            older = sorted(by_user.get(h(msgs[-1]["content"]), []), key=lambda x: x["prompt"])
            e = older[-1] if older else None
        if e is None or not model.startswith(e["provider"]):
            raise AssertionError(f"No recorded {model} response for this prompt")
        versions.append(e.get("prompt", "v1"))
        return e["response"]

    complete.versions = versions
    complete.calls = calls
    return complete
