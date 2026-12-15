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


@pytest.fixture(autouse=True)
def _no_live_env(monkeypatch, tmp_path):
    """Tests never see real credentials or the user's cache."""
    for name in ("COURTLISTENER_TOKEN", "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("BRIEFLINT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr("brieflint.cli.load_env", lambda: None)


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
