"""SPEC §10 / CLAUDE.md: document text never reaches logs, error output or error responses.

Each test puts a sentinel string in the request text, makes something go wrong (or right) with
every logger at DEBUG, and checks the sentinel appears nowhere: not in log records, not on
stdout/stderr, not in the response body.
"""

import logging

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

from brieflint.api import SERVER_ERROR, create_app, safe_exception_line
from brieflint.extract import paragraphs_from_text
from brieflint.llm import judge
from brieflint.passages import Passage

SENTINEL = "ZQX-SENTINEL-7781 the brief says confidential things"


@pytest.fixture
def all_logs(caplog):
    caplog.set_level(logging.DEBUG)
    for name in ("brieflint", "uvicorn", "uvicorn.error", "httpx", "fastapi", "starlette"):
        caplog.set_level(logging.DEBUG, logger=name)
    return caplog


def _assert_clean(*texts: str) -> None:
    for text in texts:
        assert "ZQX-SENTINEL" not in text


def _body(*extra: str) -> dict:
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    paragraphs = [p.model_dump() for p in paragraphs_from_text(text)]
    for i, t in enumerate(extra):
        paragraphs.append({"id": f"x{i}", "text": t, "location": "body"})
    return {"paragraphs": paragraphs}


def test_error_before_stream_logs_no_text(all_logs, capfd, monkeypatch):
    """An exception whose message (and chained cause) quotes document text, raised while the POST
    is handled: the log names the exception type and frames only; the client gets a plain 500."""

    def boom(paragraphs):
        try:
            raise KeyError(paragraphs[-1].text)
        except KeyError as inner:
            raise ValueError(f"cannot parse paragraph: {paragraphs[-1].text}") from inner

    monkeypatch.setattr("brieflint.api.extract_document", boom)
    with TestClient(create_app()) as client:
        response = client.post("/v1/checks", json=_body(SENTINEL))
    out, err = capfd.readouterr()
    assert response.status_code == 500
    assert response.json() == {"message": SERVER_ERROR}
    _assert_clean(response.text, all_logs.text, out, err)
    # The error is still logged, usefully.
    assert "ValueError at" in all_logs.text and "boom" in all_logs.text
    assert "caused by KeyError" in all_logs.text


def test_error_response_keeps_cors_headers(monkeypatch):
    def boom(paragraphs):
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr("brieflint.api.extract_document", boom)
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/checks", json=_body(SENTINEL), headers={"Origin": "https://localhost:3000"}
        )
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "https://localhost:3000"


def test_validation_error_does_not_echo_text(all_logs, capfd):
    """FastAPI's default 422 sends the offending input back; ours names the field only."""
    body = {"paragraphs": [{"id": "p1", "text": SENTINEL, "location": "sidebar"}]}
    with TestClient(create_app()) as client:
        response = client.post("/v1/checks", json=body)
    out, err = capfd.readouterr()
    assert response.status_code == 422
    assert "paragraphs.0.location" in response.json()["message"]
    _assert_clean(response.text, all_logs.text, out, err)


def test_successful_check_logs_no_text(all_logs, capfd, monkeypatch):
    """A normal run with every logger at DEBUG: counts and ids only."""
    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    quoted = f'The court said "{SENTINEL} and more words here."'
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "clean_excerpt")
        mock_recorded_opinions(router)
        with TestClient(create_app()) as client:
            _, events = stream_check(client, _body(SENTINEL, quoted))
    out, err = capfd.readouterr()
    assert collect(events)["summary"] is not None
    _assert_clean(all_logs.text, out, err)


async def test_llm_failure_logs_type_only(all_logs, capfd, monkeypatch):
    """A provider error message can quote the prompt (the claim is document text)."""
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    async def complete(model, messages, fmt):
        raise RuntimeError(f"provider rejected prompt: {messages[-1]['content']}")

    passages = [
        Passage(
            id="P1", text="Some opinion text.", opinion_id=1, opinion_type="lead", opinion_author=""
        )
    ]
    r = await judge(SENTINEL, "X v. Y", passages, privacy_mode=False, complete=complete)
    out, err = capfd.readouterr()
    assert r.label is None and "groq failed (RuntimeError)" in all_logs.text
    _assert_clean(all_logs.text, out, err)


def test_safe_exception_line_has_no_message():
    try:
        raise ValueError(SENTINEL)
    except ValueError as e:
        line = safe_exception_line(e)
    assert line.startswith("ValueError at ") and "ZQX" not in line
