"""D43: the eval harness (and the CLI, and scripts) refuse the production database."""

import importlib.util
import sys
from pathlib import Path

import pytest

from brieflint import cache as cache_mod
from brieflint.cache import ProductionDatabaseRefused, open_cache

PROD = "libsql://brieflint-prod-owner.turso.io"
EVAL = "libsql://brieflint-eval-owner.turso.io"
EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"


@pytest.fixture
def fake_libsql(monkeypatch, tmp_path):
    """No network: LibsqlCache is replaced by a recorder."""
    opened = []

    class FakeLibsql:
        def __init__(self, replica_path, url, token):
            opened.append(url)

    monkeypatch.setattr(cache_mod, "LibsqlCache", FakeLibsql)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "token")
    monkeypatch.setenv("BRIEFLINT_PROD_DB_URL", PROD)
    return opened


@pytest.mark.parametrize("url", [PROD, PROD + "/", " " + PROD.upper() + " "])
def test_default_open_refuses_the_production_url(monkeypatch, fake_libsql, url):
    monkeypatch.setenv("TURSO_DATABASE_URL", url)
    with pytest.raises(ProductionDatabaseRefused):
        open_cache()
    assert fake_libsql == []


def test_api_server_may_open_it(monkeypatch, fake_libsql):
    monkeypatch.setenv("TURSO_DATABASE_URL", PROD)
    open_cache(production=True)
    assert fake_libsql == [PROD]


def test_eval_cache_still_opens(monkeypatch, fake_libsql):
    monkeypatch.setenv("TURSO_DATABASE_URL", EVAL)
    open_cache()
    assert fake_libsql == [EVAL]


def test_eval_harness_refuses_the_production_url(monkeypatch, fake_libsql):
    """run_benchmark.py opens its cache with the default (non-production) open_cache."""
    monkeypatch.setenv("TURSO_DATABASE_URL", PROD)
    monkeypatch.syspath_prepend(str(EVAL_DIR))
    spec = importlib.util.spec_from_file_location("run_benchmark", EVAL_DIR / "run_benchmark.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "run_benchmark", module)
    spec.loader.exec_module(module)
    with pytest.raises(ProductionDatabaseRefused):
        module.open_cache()
    assert fake_libsql == []


def test_no_eval_script_asks_for_production():
    for path in EVAL_DIR.glob("*.py"):
        assert "production=True" not in path.read_text(encoding="utf-8"), path.name
