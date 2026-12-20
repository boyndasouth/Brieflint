"""POST /v1/checks + GET /v1/checks/{id}/events (DECISIONS D38), CORS and the request cap.
Recorded responses only."""

import json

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

from brieflint import __version__, cli
from brieflint.api import create_app
from brieflint.extract import paragraphs_from_text
from brieflint.models import CheckSummary, CitationResult

ADDIN_ORIGIN = "https://localhost:3000"


@pytest.fixture
def with_token(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")


def _cli_json(stem: str, capsys) -> dict:
    code = cli.main(["check", str(FIXTURES / f"{stem}.txt"), "--json", "--no-cache"])
    assert code in (0, 1)
    return json.loads(capsys.readouterr().out)


def _request_body(stem: str) -> dict:
    text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
    return {"paragraphs": [p.model_dump() for p in paragraphs_from_text(text)]}


@pytest.mark.parametrize(
    ("stem", "recorded"),
    [
        ("mata_excerpt", "mata_excerpt"),
        ("clean_excerpt", "clean_excerpt"),
        ("mata_excerpt_word", "mata_excerpt"),  # text of fixtures/word/fixture1_mata.docx
        ("clean_excerpt_word", "clean_excerpt"),  # text of fixtures/word/fixture2_clean.docx
        ("altered_excerpt", "altered_excerpt"),  # fixture 3 (M3)
        ("altered_excerpt_word", "altered_excerpt"),  # text of fixtures/word/fixture3_altered.docx
    ],
)
def test_stream_matches_cli(stem, recorded, with_token, capsys):
    """The streamed final result equals the synchronous one (the CLI's --json, which is
    `run_check`): same result objects, same summary (D38 item 1)."""
    with respx.mock(assert_all_called=False) as router:
        route = mock_recorded_lookup(router, recorded)
        mock_recorded_opinions(router)
        expected = _cli_json(stem, capsys)
        cli_calls = route.call_count
        with TestClient(create_app()) as client:
            accepted, events = stream_check(client, _request_body(stem))
        assert cli_calls >= 1 and route.call_count == 2 * cli_calls  # both really looked up
    assert expected["summary"]["verified"] + expected["summary"]["problems"] > 0
    assert accepted["check_id"].startswith("chk_")
    assert accepted["citation_count"] == len(expected["citations"])
    got = collect(events, order=[c["id"] for c in expected["citations"]])
    for c in got["citations"]:
        CitationResult.model_validate(c)
    CheckSummary.model_validate(got["summary"])
    assert got["citations"] == expected["citations"]
    assert got["summary"] == expected["summary"]
    assert got["budget"] is None and got["error"] is None
    # Shape of the stream: starts with progress, ends with done, progress never goes back.
    assert got["names"][0] == "progress" and got["names"][-1] == "done"
    progress = [d for n, d, _ in events if n == "progress"]
    assert [p["done"] for p in progress] == sorted(p["done"] for p in progress)
    assert progress[-1]["done"] == progress[-1]["total"] == len(expected["citations"])
    assert [i for _, _, i in events] == list(range(1, len(events) + 1))


def test_word_paragraph_ids_are_kept(with_token):
    """The add-in sends original body.paragraphs indexes as ids, with gaps for blank ones."""
    paragraphs = [
        {"id": "0", "text": "Intro."},
        {"id": "3", "text": "Varghese, 925 F.3d 1339 (11th Cir. 2019)."},
    ]
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "mata_excerpt")
        with TestClient(create_app()) as client:
            # The recorded lookup text differs, so CourtListener is not stubbed for it: run
            # offline by clearing the token for this app.
            client.app.state.services.cl = None
            _, events = stream_check(client, {"paragraphs": paragraphs})
    (c,) = collect(events)["citations"]
    assert c["paragraph_id"] == "3"
    assert c["verdict"] == "unverifiable"


def test_footnote_paragraphs_follow_their_body_paragraph(with_token):
    """D40: the add-in sends footnote paragraphs right after the body paragraph holding their
    mark, so an Id. in a footnote resolves to the cite before it, and the summary says footnotes
    were checked."""
    paragraphs = [
        {"id": "0", "text": "Varghese, 925 F.3d 1339 (11th Cir. 2019)."},
        {"id": "fn0.0.0", "text": "Id. at 1345.", "location": "footnote"},
        {"id": "1", "text": "Nothing cited here."},
    ]
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "mata_excerpt")
        with TestClient(create_app()) as client:
            client.app.state.services.cl = None  # offline, as above
            _, events = stream_check(client, {"paragraphs": paragraphs})
    result = collect(events)
    full, short = sorted(result["citations"], key=lambda c: c["id"])
    assert (full["paragraph_id"], short["paragraph_id"]) == ("0", "fn0.0.0")
    assert short["resolves_to"] == full["id"]
    assert result["summary"]["footnotes_checked"] is True


def test_health_on_root_and_v1():
    with TestClient(create_app()) as client:
        for path in ("/health", "/v1/health"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"status": "ok", "version": __version__}


def test_request_over_cap_is_413(monkeypatch):
    monkeypatch.setenv("MAX_REQUEST_CHARS", "100")
    with TestClient(create_app()) as client:
        response = client.post("/v1/checks", json={"paragraphs": [{"id": "0", "text": "x" * 101}]})
    assert response.status_code == 413
    assert "too long" in response.json()["message"]


def test_duplicate_paragraph_ids_are_rejected():
    body = {"paragraphs": [{"id": "0", "text": "a"}, {"id": "0", "text": "b"}]}
    with TestClient(create_app()) as client:
        response = client.post("/v1/checks", json=body)
    assert response.status_code == 422
    assert response.json() == {"message": "Each paragraph needs a unique id."}


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [(ADDIN_ORIGIN, True), ("https://evil.example", False)],
)
def test_cors_allow_list(origin, allowed):
    headers = {
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    with TestClient(create_app()) as client:
        response = client.options("/v1/checks", headers=headers)
    assert (response.headers.get("access-control-allow-origin") == origin) is allowed


def _preflight_allowed(origin: str) -> bool:
    headers = {"Origin": origin, "Access-Control-Request-Method": "POST"}
    with TestClient(create_app()) as client:
        response = client.options("/v1/checks", headers=headers)
    return response.headers.get("access-control-allow-origin") == origin


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("https://pr-12.brieflint.pages.dev", True),
        ("https://3f2a9c1b.brieflint.pages.dev", True),
        ("https://brieflint.pages.dev", True),  # production, from CORS_ORIGINS
        # Lookalikes (D43): all refused.
        ("https://pr-12.brieflint.pages.dev.evil.example", False),
        ("https://pr-12.brieflint-evil.pages.dev", False),
        ("https://pr-12.evilbrieflint.pages.dev", False),
        ("https://evil.example/.brieflint.pages.dev", False),
        ("https://a.b.brieflint.pages.dev", False),
        ("http://pr-12.brieflint.pages.dev", False),
        ("https://pr-12.brieflint.pages.dev:8443", False),
        ("https://pr-12xbrieflintxpages.dev", False),
        ("https://PR-12.brieflint.pages.dev", False),
        ("https://pr-12.other.pages.dev", False),
    ],
)
def test_cors_pages_previews_are_anchored(monkeypatch, origin, allowed):
    monkeypatch.setenv("CORS_ORIGINS", "https://brieflint.pages.dev")
    monkeypatch.setenv("PAGES_PROJECT", "brieflint")
    assert _preflight_allowed(origin) is allowed


@pytest.mark.parametrize("project", ["", "Brief.lint", "x.pages.dev", ".*", "a)|(.*"])
def test_cors_bad_pages_project_allows_no_previews(monkeypatch, project):
    monkeypatch.setenv("PAGES_PROJECT", project)
    assert _preflight_allowed("https://pr-1.brieflint.pages.dev") is False
    assert _preflight_allowed("https://localhost:3000") is True


def test_cors_origins_from_env(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://brieflint.pages.dev, https://localhost:3000/")
    headers = {"Origin": "https://brieflint.pages.dev", "Access-Control-Request-Method": "POST"}
    with TestClient(create_app()) as client:
        response = client.options("/v1/checks", headers=headers)
    assert response.headers["access-control-allow-origin"] == "https://brieflint.pages.dev"
