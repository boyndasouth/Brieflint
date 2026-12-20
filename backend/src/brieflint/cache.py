"""Cache for Citation Lookup results and opinion text (SPEC §4/§8, DECISIONS D4, D13).

Stores only public data: the normalized citation string (e.g. "925 F.3d 1339"), CourtListener's
per-citation status, the public cluster records it returned, and public opinion text keyed by
cluster ID, and daily usage counts (e.g. Groq calls per UTC day, D39). Never document text.

Backends:
- `SQLiteCache`: stdlib sqlite3; a file for the CLI, ":memory:" for tests.
- `LibsqlCache`: Turso via the `libsql` package (embedded replica: local file + sync to Turso).

Found results (status 200) are kept forever (clusters don't change identity). Other statuses are
kept for `NEGATIVE_TTL_S`, because CourtListener adds opinions over time. Opinion text is kept
forever by cluster ID (D13); a case with no usable text is not cached.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

NEGATIVE_TTL_S = 7 * 86400

_SCHEMA = """
CREATE TABLE IF NOT EXISTS citation_lookup (
    citation TEXT PRIMARY KEY,
    status INTEGER NOT NULL,
    clusters TEXT NOT NULL,
    error_message TEXT NOT NULL DEFAULT '',
    fetched_at REAL NOT NULL
)
"""
_OPINION_SCHEMA = """
CREATE TABLE IF NOT EXISTS opinion_text (
    cluster_id INTEGER PRIMARY KEY,
    opinions TEXT NOT NULL,
    fetched_at REAL NOT NULL
)
"""

_COUNTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_counter (
    name TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (name, day)
)
"""

# Cluster fields worth keeping; anything else in the response is dropped before caching.
_CLUSTER_FIELDS = (
    "id",
    "absolute_url",
    "case_name",
    "case_name_short",
    "case_name_full",
    "date_filed",
    "docket_id",
    "court",
    "court_id",
    "citations",
    "precedential_status",
)


def slim_cluster(cluster: dict[str, Any]) -> dict[str, Any]:
    return {k: cluster[k] for k in _CLUSTER_FIELDS if k in cluster}


@dataclass
class CachedLookup:
    citation: str
    status: int
    clusters: list[dict[str, Any]]
    error_message: str
    fetched_at: float


class Cache(Protocol):
    async def get_lookups(self, citations: list[str]) -> dict[str, CachedLookup]: ...

    async def put_lookup(
        self, citation: str, status: int, clusters: list[dict[str, Any]], error_message: str
    ) -> None: ...

    async def get_opinions(self, cluster_ids: list[int]) -> dict[int, list[dict[str, Any]]]: ...

    async def put_opinions(self, cluster_id: int, opinions: list[dict[str, Any]]) -> None: ...

    async def get_count(self, name: str, day: str) -> int: ...

    async def add_count(self, name: str, day: str, n: int = 1) -> int: ...

    async def close(self) -> None: ...


class _DbApiCache:
    """Shared logic for sqlite3-compatible connections (sqlite3 and libsql)."""

    def __init__(self, conn: Any, clock: Any = time.time) -> None:
        self._conn = conn
        self._clock = clock
        self._conn.execute(_SCHEMA)
        self._conn.execute(_OPINION_SCHEMA)
        self._conn.execute(_COUNTER_SCHEMA)
        self._conn.commit()

    def _get(self, citations: list[str]) -> dict[str, CachedLookup]:
        out: dict[str, CachedLookup] = {}
        now = self._clock()
        for cite in citations:
            row = self._conn.execute(
                "SELECT status, clusters, error_message, fetched_at FROM citation_lookup "
                "WHERE citation = ?",
                (cite,),
            ).fetchone()
            if row is None:
                continue
            status, clusters, err, fetched_at = row
            if status != 200 and now - fetched_at > NEGATIVE_TTL_S:
                continue
            out[cite] = CachedLookup(cite, int(status), json.loads(clusters), err, fetched_at)
        return out

    def _put(self, cite: str, status: int, clusters: list[dict[str, Any]], err: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO citation_lookup "
            "(citation, status, clusters, error_message, fetched_at) VALUES (?, ?, ?, ?, ?)",
            (cite, status, json.dumps([slim_cluster(c) for c in clusters]), err, self._clock()),
        )
        self._conn.commit()

    def _get_opinions(self, cluster_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        out: dict[int, list[dict[str, Any]]] = {}
        for cid in cluster_ids:
            row = self._conn.execute(
                "SELECT opinions FROM opinion_text WHERE cluster_id = ?", (cid,)
            ).fetchone()
            if row is not None:
                out[cid] = json.loads(row[0])
        return out

    def _put_opinions(self, cluster_id: int, opinions: list[dict[str, Any]]) -> None:
        if not opinions:
            return
        self._conn.execute(
            "INSERT OR REPLACE INTO opinion_text (cluster_id, opinions, fetched_at) "
            "VALUES (?, ?, ?)",
            (cluster_id, json.dumps(opinions, ensure_ascii=False), self._clock()),
        )
        self._conn.commit()

    def _get_count(self, name: str, day: str) -> int:
        row = self._conn.execute(
            "SELECT count FROM daily_counter WHERE name = ? AND day = ?", (name, day)
        ).fetchone()
        return int(row[0]) if row else 0

    def _add_count(self, name: str, day: str, n: int) -> int:
        self._conn.execute(
            "INSERT INTO daily_counter (name, day, count) VALUES (?, ?, ?) "
            "ON CONFLICT (name, day) DO UPDATE SET count = count + excluded.count",
            (name, day, n),
        )
        self._conn.commit()
        return self._get_count(name, day)


class SQLiteCache(_DbApiCache):
    def __init__(self, path: str | Path = ":memory:", clock: Any = time.time) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(sqlite3.connect(str(path)), clock)

    async def get_lookups(self, citations: list[str]) -> dict[str, CachedLookup]:
        return self._get(citations)

    async def put_lookup(
        self, citation: str, status: int, clusters: list[dict[str, Any]], error_message: str
    ) -> None:
        self._put(citation, status, clusters, error_message)

    async def get_opinions(self, cluster_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        return self._get_opinions(cluster_ids)

    async def put_opinions(self, cluster_id: int, opinions: list[dict[str, Any]]) -> None:
        self._put_opinions(cluster_id, opinions)

    async def get_count(self, name: str, day: str) -> int:
        return self._get_count(name, day)

    async def add_count(self, name: str, day: str, n: int = 1) -> int:
        return self._add_count(name, day, n)

    async def close(self) -> None:
        self._conn.close()


class LibsqlCache(_DbApiCache):
    """Turso embedded replica. Reads are local; writes go to Turso and sync back."""

    def __init__(self, replica_path: Path, url: str, auth_token: str) -> None:
        import libsql  # imported lazily: only needed when Turso is configured

        replica_path.parent.mkdir(parents=True, exist_ok=True)
        conn = libsql.connect(str(replica_path), sync_url=url, auth_token=auth_token)
        conn.sync()
        super().__init__(conn)

    async def get_lookups(self, citations: list[str]) -> dict[str, CachedLookup]:
        return await asyncio.to_thread(self._get, citations)

    async def put_lookup(
        self, citation: str, status: int, clusters: list[dict[str, Any]], error_message: str
    ) -> None:
        await asyncio.to_thread(self._put, citation, status, clusters, error_message)

    async def get_opinions(self, cluster_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        return await asyncio.to_thread(self._get_opinions, cluster_ids)

    async def put_opinions(self, cluster_id: int, opinions: list[dict[str, Any]]) -> None:
        await asyncio.to_thread(self._put_opinions, cluster_id, opinions)

    async def get_count(self, name: str, day: str) -> int:
        return await asyncio.to_thread(self._get_count, name, day)

    async def add_count(self, name: str, day: str, n: int = 1) -> int:
        return await asyncio.to_thread(self._add_count, name, day, n)

    async def close(self) -> None:
        await asyncio.to_thread(self._conn.sync)
        self._conn.close()


def default_cache_dir() -> Path:
    base = os.environ.get("BRIEFLINT_CACHE_DIR")
    if base:
        return Path(base)
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "brieflint"
    return Path.home() / ".cache" / "brieflint"


class ProductionDatabaseRefused(RuntimeError):
    """The production database was configured for something other than the API server (D43)."""


def _db_key(url: str) -> str:
    return url.strip().rstrip("/").lower()


def open_cache(*, enabled: bool = True, production: bool = False) -> Cache:
    """Turso if TURSO_DATABASE_URL and TURSO_AUTH_TOKEN are set, else a local SQLite file.

    D43: production has its own Turso database, named by BRIEFLINT_PROD_DB_URL. Only the API
    server passes `production=True`; the CLI, the eval harness and every script are refused it,
    so an eval run can't read from or write to the production database by mistake.
    """
    if not enabled:
        return SQLiteCache(":memory:")
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    prod = os.environ.get("BRIEFLINT_PROD_DB_URL", "").strip()
    if url and prod and _db_key(url) == _db_key(prod) and not production:
        raise ProductionDatabaseRefused(
            "TURSO_DATABASE_URL is the production database (BRIEFLINT_PROD_DB_URL). Only the API "
            "server may use it; point evals and the CLI at the eval cache instead."
        )
    if url and token:
        return LibsqlCache(default_cache_dir() / "turso-replica.db", url, token)
    return SQLiteCache(default_cache_dir() / "cache.sqlite")
