"""Streamed checks with C4 (M4 exit check): the response never carries unverified opinion text,
privacy mode makes zero LLM calls on the server, and the pane gets what the CLI prints.
Recorded CourtListener and Groq responses only."""

import json

import pytest
import respx
from conftest import (
    FIXTURES,
    collect,
    mock_recorded_lookup,
    mock_recorded_opinions,
    recorded_llm,
    stream_check,
)
from fastapi.testclient import TestClient
from test_nli import StubNLI

from brieflint import cli
from brieflint.api import create_app
from brieflint.evidence import strip_unverified
from brieflint.extract import paragraphs_from_text
from brieflint.models import (
    CitationResult,
    Evidence,
    Finding,
    PropositionDetail,
)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("GROQ_API_KEY", "replay")


def body(stem: str, **options) -> dict:
    text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
    return {
        "paragraphs": [p.model_dump() for p in paragraphs_from_text(text)],
        "options": {"depth": "full", **options},
    }


def assert_only_verified_text(citations: list[dict]) -> None:
    """Every snippet and every C4 passage in the response is backed by verified evidence."""
    for c in citations:
        for f in c["findings"]:
            ev = f["evidence"]
            if ev is not None and ev["snippet"]:
                assert ev["verified"], (c["matched_text"], f["check"])
            p = f.get("proposition")
            if p and p["passage_text"]:
                assert ev is not None and ev["verified"]
                assert p["passage_text"]  # and it came from the opinion (verified in pipeline)


@pytest.mark.parametrize("stem", ["clean_excerpt", "altered_excerpt"])
def test_api_matches_cli_and_shows_only_verified_text(stem, env, monkeypatch, capsys):
    monkeypatch.setattr("brieflint.llm._litellm_complete", recorded_llm(stem))
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        mock_recorded_opinions(router)
        code = cli.main(["check", str(FIXTURES / f"{stem}.txt"), "--json", "--no-cache"])
        expected = json.loads(capsys.readouterr().out)
        with TestClient(create_app()) as client:
            _, events = stream_check(client, body(stem))
    assert code in (0, 1)
    got = collect(events, order=[c["id"] for c in expected["citations"]])
    assert got["citations"] == expected["citations"]
    assert got["summary"] == expected["summary"]
    assert_only_verified_text(got["citations"])
    props = [f for c in got["citations"] for f in c["findings"] if f["check"] == "proposition"]
    assert props and any(f["proposition"]["passage_text"] for f in props)
    if stem == "altered_excerpt":
        fishoff = next(c for c in got["citations"] if c["matched_text"] == "634 F.3d 647")
        assert fishoff["verdict"] == "problem"


def test_privacy_mode_is_enforced_on_the_server(env, monkeypatch):
    """D25 item 4: with privacy_mode the server makes no LLM call, whatever the client does."""
    calls = []

    async def spy(*args, **kwargs):
        calls.append(args)
        raise AssertionError("LLM called in privacy mode")

    monkeypatch.setattr("brieflint.llm._litellm_complete", spy)
    monkeypatch.setattr("brieflint.api.get_nli", lambda: StubNLI())  # NLI on, LLM key set
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "altered_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            _, events = stream_check(client, body("altered_excerpt", privacy_mode=True))
    got = collect(events)
    assert got["summary"] is not None and calls == []
    props = [f for c in got["citations"] for f in c["findings"] if f["check"] == "proposition"]
    assert props and all(f["stage"] != "llm" for f in props)


def test_strip_unverified_blanks_anything_not_verified():
    bad = Finding(
        check="proposition",
        status="unknown",
        summary="x",
        evidence=Evidence(snippet="made up", source_url="u", verified=False),
        proposition=PropositionDetail(claim="c", passage_text="made up passage"),
    )
    orphan = Finding(
        check="proposition",
        status="pass",
        summary="x",
        proposition=PropositionDetail(claim="c", passage_text="no evidence at all"),
    )
    r = CitationResult(
        id="c1",
        paragraph_id="p1",
        matched_text="1 F.3d 1",
        full_text="1 F.3d 1",
        kind="full",
        verdict="unverifiable",
        findings=[bad, orphan],
    )
    assert strip_unverified([r]) == 3
    assert bad.evidence.snippet == "" and bad.proposition.passage_text == ""
    assert orphan.proposition.passage_text == ""
