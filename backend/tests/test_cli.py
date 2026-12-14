import pytest

from brieflint.cli import main


def test_check_not_implemented_yet(tmp_path):
    f = tmp_path / "brief.txt"
    f.write_text("x", encoding="utf-8")
    assert main(["check", str(f)]) == 2


def test_requires_command():
    with pytest.raises(SystemExit):
        main([])
