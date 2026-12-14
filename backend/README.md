# Brieflint backend

FastAPI service and `brieflint` CLI. See the root README and SPEC.md.

```
uv sync
uv run pytest -q
uv run uvicorn brieflint.api:app --reload --port 8000
```
