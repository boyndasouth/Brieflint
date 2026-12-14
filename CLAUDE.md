# CLAUDE.md — Brieflint

Brieflint is a Word add-in + Python backend that checks legal citations in a brief: existence, metadata, quote fidelity, and proposition support, with verified evidence for every finding. **SPEC.md is the plan; read it before starting any milestone.**

## Source of truth (highest first)
1. Real behaviour and official docs of external systems (Office.js / Word API, CourtListener API, eyecite). If the spec contradicts them, they win.
2. `DECISIONS.md`: an entry overrides the SPEC text it names.
3. `SPEC.md`.

If you need to depart from the spec, **stop and propose a DECISIONS entry** (`D<n>: title · context · decision · status: Open|Review|Approved`) before coding it. Don't silently change scope.

## How we work
- **One milestone per session** (M0–M7 in SPEC §12). Start by restating the milestone's goal and exit check, then give a short plan, then build.
- Build in thin vertical slices; run tests after each slice.
- End every milestone by running its exit check and reporting the result honestly, with what passed, what didn't, and what's left.
- Keep changes reviewable: small commits, clear messages (`M3: quote fidelity with ellipsis splitting`).
- When unsure whether an Office.js or CourtListener feature exists or how it behaves, say so and check the docs. Don't guess API names.

## Commands
Backend (from `backend/`, Python 3.12 via **uv**):
```
uv sync
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run uvicorn brieflint.api:app --reload --port 8000
uv run brieflint check tests/fixtures/mata_excerpt.txt
```
Add-in (from `addin/`, Node LTS):
```
npm install
npm run dev-server        # https://localhost:3000 (uses office-addin-dev-certs)
npm start                 # sideloads into Word desktop
npm run build && npm run lint && npx tsc --noEmit
```
Word on the web: Insert → Add-ins → Upload My Add-in → `addin/manifest.xml`.

Eval (from repo root):
```
uv run --project backend python eval/run_benchmark.py --subset 200 --resume
uv run --project backend python eval/report.py
```

## Non-negotiable rules
- **Evidence-or-nothing.** Never return `verified`, `pass`, or "supports" unless `evidence.py` has string-verified the snippet against the fetched opinion text. Failed verification → `unknown` / `unverifiable`.
- **Never persist or log document text.** Log counts, IDs, timings, verdicts only.
- **LLM prompts get claim sentences + opinion passages only**, never the whole brief. Privacy mode = zero LLM calls, enforced server-side.
- **Tests never call CourtListener or LLMs live.** Use `respx` with recorded JSON in `backend/tests/recorded/`. Live calls only in the eval harness and manual checks.
- **Respect CourtListener limits** (`ratelimit.py`, limits from env). Batch citation lookups (≤250 per request); cache opinions forever by cluster ID; honour `Retry-After`.
- **Never invent numbers.** Benchmark results come only from `eval/reports/`; paper baselines only from the paper. Leave a cell blank rather than estimate.
- Secrets only in `.env` / host secrets. Never commit tokens; keep `.env.example` current.
- User-facing text is plain legal English, not ML jargon. Include the "not legal advice / not a citator" disclaimer.

## Code conventions
- Python: type hints everywhere, Pydantic v2 models in `models.py` shared by API and CLI, `httpx.AsyncClient`, ruff (format + lint), pytest.
- One module per check (`metadata.py`, `quotes.py`, `proposition.py`); each returns `Finding` objects; `verdict.py` is the only place that turns findings into a verdict.
- TypeScript: strict mode, function components, Fluent UI v9 only (no other UI kit), all Word calls inside `Word.run` with minimal `context.sync()` calls (batch loads).
- Feature-detect Word APIs with `Office.context.requirements.isSetSupported("WordApi", "1.4")` etc. and hide unsupported features instead of crashing.
- The API contract in SPEC §6 is the source for both `models.py` and `addin/src/api/types.ts`. Change both together.

## Environment notes (Windows dev machine)
- Keep the repo **outside OneDrive** (e.g. `C:\dev\brieflint`).
- Python 3.12 via uv; avoid packages that need MSVC builds. If one does, flag it and suggest an alternative.
- `.gitattributes` with `* text=auto eol=lf`; CI runs ruff format on Linux.
- Dev HTTPS certs: `npx office-addin-dev-certs install` (one-time; accept the prompt).
- No GPU: the NLI model runs on CPU. Keep the model base-sized and load it once at startup.

## Known gotchas
- Word `search()` strings max 255 chars, so search on the reporter cite (`925 F.3d 1339`), not the full case name.
- `insertComment` needs WordApi 1.4; footnotes need WordApi 1.5.
- The XML add-in-only manifest is used on purpose: the unified JSON manifest can't be sideloaded on Word on the web (see DECISIONS).
- eyecite: run `clean_text` first; use `resolve_citations` so `Id.`/`supra`/short cites map to their full cite.
- Quotes in briefs use smart quotes, brackets for alterations, and ellipses for omissions. Normalize before matching and match ellipsis-split fragments in order.
- HF Spaces sleep when idle: the pane pings `/health` on open and shows a "waking server" state.
- Free-tier LLMs throw 429/503. LiteLLM fallback Groq → Gemini, then mark C4 `unknown` rather than fail the whole check.

## Done means
Exit check passed, tests green, lint/format clean, README/DECISIONS updated if behaviour changed, and a 3–5 line summary of what changed and what's next.
