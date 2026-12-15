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

`brieflint check` options: `--json`, `--offline` (don't contact CourtListener), `--no-cache`,
`--depth fast` (existence and metadata only, no opinion fetches). Exit code 0 = no problems,
1 = problems found, 2 = error. Checks: existence (C1), metadata (C2) and quote fidelity (C3, M3).
Proposition support (C4) comes in M4. Under a quote that differs or isn't found, the table prints
the brief's quote, the opinion's text, a word diff (`[-only in the brief-]`, `{+only in the
opinion+}`) and the opinion's link.

## Configuration

Copy `../.env.example` to `../.env`. `COURTLISTENER_TOKEN` enables case lookups; without it,
case citations come back `unverifiable`. Rate limits come from the `CL_*` variables (DECISIONS D2).

Cache: Turso if `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set, otherwise a local SQLite file
in `%LOCALAPPDATA%\brieflint` (Windows) or `~/.cache/brieflint` (override: `BRIEFLINT_CACHE_DIR`).
It stores only citation strings, CourtListener statuses, public case records and public opinion
text (by cluster ID, kept forever). It never stores document text.

## Recorded CourtListener responses

Tests never call CourtListener. They replay `tests/recorded/*.citation_lookup.json` and
`tests/recorded/opinions/<cluster_id>.json`. To re-record (uses your token; one Citation Lookup
request per fixture, and one opinions request per case not yet recorded):

```
uv run python scripts/record_cl.py tests/fixtures/mata_excerpt.txt tests/fixtures/clean_excerpt.txt tests/fixtures/altered_excerpt.txt
uv run python scripts/record_opinions.py 8441479 783938 205969 112457 797051
```

Fixture 3 (`altered_excerpt.txt`) reuses the cases recorded for fixture 2, so it needs no extra
opinion requests.
