# Brieflint backend

FastAPI service and `brieflint` CLI. See the root README and SPEC.md.
Not legal advice. Brieflint is not a citator: it does not tell you whether a case is still good law.

```
uv sync
uv run pytest -q
uv run uvicorn brieflint.api:app --reload --port 8000
uv run brieflint check tests/fixtures/mata_excerpt.txt          # table + summary line
uv run brieflint check tests/fixtures/mata_excerpt.txt --json   # SPEC §6 result objects
```

`brieflint check` options: `--json`, `--offline` (don't contact CourtListener), `--no-cache`.
Exit code 0 = no problems, 1 = problems found, 2 = error. M1 runs existence (C1) and metadata
(C2) checks only; quote and proposition checks come in M3/M4.

## Configuration

Copy `../.env.example` to `../.env`. `COURTLISTENER_TOKEN` enables case lookups; without it,
case citations come back `unverifiable`. Rate limits come from the `CL_*` variables (DECISIONS D2).

Cache: Turso if `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set, otherwise a local SQLite file
in `%LOCALAPPDATA%\brieflint` (Windows) or `~/.cache/brieflint` (override: `BRIEFLINT_CACHE_DIR`).
It stores only citation strings, CourtListener statuses and public case records. It never stores
document text.

## Recorded CourtListener responses

Tests never call CourtListener. They replay `tests/recorded/*.citation_lookup.json`. To re-record
(uses your token, one Citation Lookup request per fixture):

```
uv run python scripts/record_cl.py tests/fixtures/mata_excerpt.txt tests/fixtures/clean_excerpt.txt
```
