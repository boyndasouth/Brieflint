"""D43: the Space repo gets an explicit allow-list from backend/, nothing else."""

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "stage_space", Path(__file__).resolve().parents[1] / "scripts" / "stage_space.py"
)
stage_space = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stage_space)


def test_stage_holds_only_the_allow_list(tmp_path):
    stage_space.stage(tmp_path / "space")
    files = {
        p.relative_to(tmp_path / "space").as_posix()
        for p in (tmp_path / "space").rglob("*")
        if p.is_file()
    }
    assert {"Dockerfile", "pyproject.toml", "uv.lock", "README.md", ".dockerignore"} <= files
    assert "src/brieflint/api.py" in files
    assert all(stage_space.allowed(f) for f in files)
    assert not any(f.startswith(("tests/", "scripts/", "eval/")) or ".env" in f for f in files)
    # The Space README is the one with Space front matter, not the backend's.
    assert (tmp_path / "space" / "README.md").read_text(encoding="utf-8").startswith("---\n")


@pytest.mark.parametrize(
    "rel",
    [
        ".env",
        ".env.production",
        "src/brieflint/.env",
        "tests/test_api.py",
        "tests/recorded/mata_excerpt.citation_lookup.json",
        "eval/data/m5/verify/privacy.json",
        "fixtures/mata_excerpt.txt",
        "src/brieflint/data.json",
        "src/brieflint/../../.env",
        "README.md.bak",
    ],
)
def test_anything_else_is_refused(tmp_path, rel):
    assert not stage_space.allowed(rel)
    stray = tmp_path / rel.replace("../", "")
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("x", encoding="utf-8")
    assert stage_space.offending(tmp_path)


def test_stage_refuses_a_non_empty_target(tmp_path):
    (tmp_path / "leftover.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        stage_space.stage(tmp_path)
