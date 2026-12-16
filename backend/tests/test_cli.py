import json

import pytest
import respx
from conftest import FIXTURES

from brieflint.cli import DISCLAIMER, main


@respx.mock  # any unmocked HTTP call fails the test
def test_check_offline_prints_table_summary_and_disclaimer(capsys):
    code = main(["check", str(FIXTURES / "clean_excerpt.txt"), "--depth", "fast"])
    out = capsys.readouterr().out
    assert code == 0
    assert "556 U.S." not in out  # sanity: only the fixture's cites
    assert "496 U.S. 384" in out
    assert (
        "12 citations · 0 verified · 0 problems · 0 warnings · 10 unverifiable · 2 not checked"
        in out
    )
    assert DISCLAIMER in out


@respx.mock
def test_check_json_outputs_spec_objects(capsys, tmp_path):
    f = tmp_path / "brief.txt"
    f.write_text("See Smith v. Jones, 982 N.E.4th 701 (Ill. 2019).", encoding="utf-8")
    code = main(["check", str(f), "--json", "--depth", "fast"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1  # a problem was found
    (c,) = payload["citations"]
    assert c["verdict"] == "problem"
    assert c["kind"] == "full"
    assert c["findings"][0]["summary"] == "No such reporter: N.E.4th."
    assert payload["summary"]["problems"] == 1


def test_missing_file_is_an_error(tmp_path, capsys):
    assert main(["check", str(tmp_path / "nope.txt")]) == 2


def test_requires_command():
    with pytest.raises(SystemExit):
        main([])


def test_fixture3_prints_the_quote_diff(capsys, monkeypatch):
    """M3 exit check, CLI side: the altered quote is a problem and the diff is printed."""
    from conftest import mock_recorded_lookup, mock_recorded_opinions

    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "altered_excerpt")
        mock_recorded_opinions(router)
        code = main(["check", str(FIXTURES / "altered_excerpt.txt"), "--no-cache"])
    out = capsys.readouterr().out
    assert code == 1
    assert "PROBLEM       Quote not found in opinion." in out
    assert '  Brief:   "Incorrect legal statements are sanctionable under Rule 11(b)(2)' in out
    assert "  Changes: Incorrect legal statements are {+not+} sanctionable" in out
    assert "  Link:    https://www.courtlistener.com/opinion/783938/" in out
    assert "Diff: [-words-] only in the brief, {+words+} only in the opinion." in out
    assert "9 citations · 8 verified · 1 problems · 0 warnings" in out


def test_summary_line_counts_quotes_over_the_limit():
    from brieflint.cli import summary_line

    assert summary_line([], quotes_over_limit=3).endswith(
        " · 3 quotes not checked (checking limit)"
    )
    assert "checking limit" not in summary_line([])


def test_fixture3_prints_the_proposition_block(capsys, monkeypatch):
    """M4 exit check, CLI side: Fishoff is a problem, with the claim, the key terms searched,
    the reason and which stage decided; replayed CourtListener and Groq responses."""
    from conftest import mock_recorded_lookup, mock_recorded_opinions, recorded_llm

    import brieflint.pipeline as pipeline

    monkeypatch.setenv("COURTLISTENER_TOKEN", "test-token")
    monkeypatch.setenv("GROQ_API_KEY", "replay")
    complete = recorded_llm("altered_excerpt")
    real = pipeline.run_checks

    async def with_replay(*args, **kwargs):
        return await real(*args, **{**kwargs, "llm_complete": complete})

    monkeypatch.setattr(pipeline, "run_checks", with_replay)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, "altered_excerpt")
        mock_recorded_opinions(router)
        code = main(["check", str(FIXTURES / "altered_excerpt.txt"), "--no-cache"])
    out = capsys.readouterr().out
    assert code == 1
    assert (
        "The opinion doesn't address this statement. None of its key terms appear anywhere" in out
    )
    assert "  Claim:   \"A district court must award attorney's fees" in out
    assert "  Searched the opinion for: attorney fee (0), prevailing party (0)" in out
    assert "  Decided by: AI review" in out
    assert "  Link:    https://www.courtlistener.com/opinion/205969/" in out
    assert "· 2 problems ·" in out


def test_table_shows_the_finding_and_the_check_that_could_not_run():
    """D35: a warning cite shows its reason and, as a note, the proposition it couldn't check."""
    from brieflint.cli import render_table
    from brieflint.models import CitationResult, Finding

    r = CitationResult(
        id="c1",
        paragraph_id="p1",
        matched_text="925 F.3d 1339",
        full_text="Smith v. Jones, 925 F.3d 1339",
        kind="full",
        verdict="warning",
        findings=[
            Finding(check="quote", status="fail", summary="Quote differs from the opinion."),
            Finding(check="proposition", status="unknown", summary="Undecided."),
        ],
        notes=["Proposition couldn't be checked: Undecided."],
    )
    out = render_table([r])
    assert "Quote differs from the opinion." in out
    assert "Note: Proposition couldn't be checked: Undecided." in out
