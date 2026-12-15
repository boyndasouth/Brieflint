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
