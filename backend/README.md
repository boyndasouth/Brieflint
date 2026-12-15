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
`--depth fast` (C1–C3: existence, metadata, quotes; no proposition checks), `--privacy-mode` (no LLM
calls). Exit code 0 = no problems, 1 = problems found, 2 = error. Checks: existence (C1),
metadata (C2), quote fidelity (C3, M3) and proposition support (C4, M4). Under a quote that
differs or isn't found, the table prints the brief's quote, the opinion's text, a word diff
(`[-only in the brief-]`, `{+only in the opinion+}`) and the opinion's link. Under a proposition
warning or problem it prints the claim, the verified opinion passage, the key terms searched,
why, which stage decided, and the link.

C4 needs the NLI model and/or an LLM key. The model is an optional extra (CPU-only torch on Linux;
about 700 MB download on first use):

```
uv sync --extra nli
```

Without it, and without `GROQ_API_KEY`, propositions aren't checked (the CLI says so).

## Configuration

Copy `../.env.example` to `../.env`. `COURTLISTENER_TOKEN` enables case lookups; without it,
case citations come back `unverifiable`. Rate limits come from the `CL_*` variables (DECISIONS D2).

Cache: Turso if `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set, otherwise a local SQLite file
in `%LOCALAPPDATA%\brieflint` (Windows) or `~/.cache/brieflint` (override: `BRIEFLINT_CACHE_DIR`).
It stores only citation strings, CourtListener statuses, public case records and public opinion
text (by cluster ID, kept forever). It never stores document text.

## Configuration for C4

`BRIEFLINT_NLI` (`on`/`off`), `BRIEFLINT_NLI_MODEL` (default `cross-encoder/nli-deberta-v3-base`,
DECISIONS D24), `GROQ_API_KEY`, `GROQ_MODEL`, `GEMINI_FALLBACK` (default `false`, see the root
README's data handling), `GEMINI_API_KEY`, `GEMINI_MODEL`, `C4_NOT_ADDRESSED_PROBLEM` (default on,
D22). See `../.env.example`.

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

## Recorded LLM responses

Tests never call an LLM. They replay `tests/recorded/llm/<fixture>.json`, keyed by a hash of the
prompt (the prompt text isn't stored). To re-record (live Groq calls, one per C4 claim, about 18
for fixtures 2 and 3, spaced 20 s apart for Groq's token limit; CourtListener is replayed):

```
uv run python scripts/record_llm.py                # caps: --max-groq 20
```

`eval/m4_fixture_run.py` runs fixtures 1–3 with the real NLI model and the recordings (no live
calls) and writes `eval/reports/m4_fixtures.json`.
