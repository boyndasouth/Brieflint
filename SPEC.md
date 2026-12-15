# Brieflint — SPEC

> A Microsoft Word add-in that checks every legal citation in a brief **before it is filed**: does the case exist, do the name/court/year match, does the quoted language actually appear in the opinion, and does the opinion actually support the proposition it is cited for. Every finding comes with evidence from the source opinion.

Working name: **Brieflint** (rename freely; avoid "Shepard"/"KeyCite", which are trademarks).

Status: v0.1 spec · Dec 2026 · one-week build · free-tier only

---

## 1. Why this exists

- Courts keep seeing AI-hallucinated citations. Damien Charlotin's tracker counts ~700+ legal decisions about hallucinated content; Princeton's POLARIS lab has identified 1,000+ filings containing hallucinated citations. Sanctions are rising.
- Existing free tooling (CourtListener's Citation Lookup API) answers one question: *does this citation resolve to a real case?* The harder, more common failures are **real cases with fabricated quotes** and **real cases cited for propositions they don't support**. These pass an existence check.
- Lawyers draft in Word. A checker that lives in a separate website is one more copy-paste step that busy people skip. Brieflint runs where the brief is written and leaves its findings as Word comments, like a careful associate.

### What makes it stand out
1. **Beyond existence**: quote fidelity + proposition support, not just "case found".
2. **Evidence-or-nothing**: the checker cannot hallucinate. Every "supported"/"quote found" verdict carries a snippet that is string-verified against the fetched opinion text before it's shown. If evidence can't be verified, the verdict becomes `unverifiable`, never `verified`.
3. **Cost-aware cascade**: cheap deterministic checks → local NLI model → LLM judge only for the uncertain remainder. The README reports how many citations each stage resolved.
4. **Measured on a public benchmark**: LePhantomCite (Princeton, 2026; 1,300 brief excerpts, 4,499 citation instances, 1,107 hallucinated), with per-category recall, false-positive rate on clean citations, and ablations.
5. **Confidentiality by design**: a privacy mode that sends nothing to any LLM provider, and a backend that never stores document text.

### Roles it targets
AI engineer / forward deployed engineer: shipping into a customer's existing tool (Office.js), domain-specific evals, rate-limited third-party data, privacy constraints, graceful degradation.

---

## 2. Scope

### In scope (v1)
- US case-law citations (full, short-form, `Id.`, `supra`) extracted with **eyecite**.
- Checks: existence, metadata match, quote fidelity, proposition support (see §5).
- Word add-in task pane (Word desktop on Windows + Word on the web).
- Findings as a ranked list, click-to-jump, highlight, and "write findings as Word comments".
- Public **web playground** (paste text) using the same backend and UI components, for people without Word.
- Benchmark harness + results in the README.

### Non-goals (state these in the README)
- **Not a citator**: does not say whether a case is still good law (no negative-treatment data on the free tier).
- Statutes, regulations, law reviews: detected and listed as `not_checked`, not verified.
- Non-US law.
- AppSource/Marketplace publishing (sideload + public manifest URL only).
- User accounts / auth.
- Legal advice. UI and README carry a clear disclaimer.

---

## 3. Users and core flow

**Primary user:** an attorney, paralegal, or pro se litigant finishing a brief in Word.

1. Open the Brieflint pane → **Check document**.
2. The pane reads paragraphs (and footnotes, if supported, see §7.3), sends text to the backend, and streams results in as each citation finishes.
3. Summary bar: `42 citations · 36 verified · 3 problems · 2 warnings · 1 unverifiable`.
4. List sorted by severity. Each item shows the citation, verdict chip, one-line reason, and an evidence drawer (opinion snippet + CourtListener link).
5. Clicking an item selects and highlights that citation in the document.
6. **Add as comments** inserts one Word comment per problem/warning, anchored on the citation.
7. **Privacy mode** toggle: existence + metadata + quote checks only; no LLM calls.

---

## 4. Architecture

```
Word (desktop / web)                     Browser
 └─ Task pane (React + TS + Fluent UI v9)  └─ Web playground (same UI package)
          │  HTTPS (JSON + SSE)                    │
          ▼                                        ▼
   Backend API (Python 3.12, FastAPI, Docker on Hugging Face Spaces)
     ├─ extract.py      eyecite: clean_text → get_citations → resolve_citations
     ├─ courtlistener.py Citation Lookup API (batch ≤250 cites/request) + opinion fetch
     ├─ ratelimit.py    token buckets matching CourtListener limits; budget-aware degradation
     ├─ metadata.py     case name / court / year comparison
     ├─ quotes.py       quote extraction + fuzzy match against opinion text
     ├─ proposition.py  BM25 passage retrieval → NLI cross-encoder → LLM judge (cascade)
     ├─ evidence.py     verifies every evidence snippet exists in source text
     ├─ verdict.py      combines findings → verdict
     └─ cache.py        Turso (libSQL): resolved citations, opinion text, eval runs
External: CourtListener API · Groq (primary LLM) · Gemini (fallback) · HF Hub (NLI weights)
Static hosting: Cloudflare Pages (add-in assets + manifest + playground)
```

### Stack and why (new-to-you tools in **bold**)
| Layer | Choice | Notes |
|---|---|---|
| Add-in | **Office.js**, **Yeoman Office generator** (React + TS task pane), **Fluent UI React v9** | Native-looking pane |
| Manifest | **Add-in-only XML manifest** | The unified JSON manifest can't be sideloaded on Word on the web yet. XML works on web + desktop. Logged as a decision. |
| Citation parsing | **eyecite** (Free Law Project) | Handles short cites, Id., supra resolution |
| Legal data | **CourtListener REST v4** (Citation Lookup + opinions) | Free token; apply for the free **EDU membership** on day 0 for higher limits |
| Retrieval | **bm25s** | Fast, pure Python |
| NLI | **DeBERTa-v3 NLI cross-encoder** via `transformers` on CPU | Pick the exact checkpoint at M4 and record it in DECISIONS |
| Fuzzy matching | **rapidfuzz** | Quote fidelity |
| LLM | Groq (gpt-oss-120b / 20b) via LiteLLM, Gemini Flash-Lite fallback | Free tiers, no credit card |
| API | FastAPI + **SSE** (`sse-starlette`) | FastAPI kept on purpose: the novelty budget goes to Office.js and the legal pipeline |
| Python tooling | **uv** | Avoids the Windows native-build friction |
| Cache/DB | **Turso (libSQL)** | Persists across Space restarts |
| Backend hosting | **Hugging Face Spaces (Docker, free CPU)** | Enough RAM for the NLI model in-process |
| Frontend hosting | **Cloudflare Pages** | HTTPS required for add-ins; preview deploys per PR |
| Test mocks | **respx** + recorded JSON fixtures | Tests never hit CourtListener live |

---

## 5. Checks and verdicts

Each citation gets a list of `findings`. Each finding is `pass | fail | unknown`.

| ID | Check | How | Cost |
|---|---|---|---|
| C1 | **Existence** | CourtListener Citation Lookup; status found / not found / ambiguous / unknown reporter | 1 request per ≤250 citations |
| C2 | **Metadata** | Compare the brief's case name (token-set similarity after normalizing "v.", Inc., Co., etc.), court and year to the resolved cluster | none (data from C1) |
| C3 | **Quote fidelity** | Pull quoted strings that are attached to the citation (same or previous sentence, or parenthetical). Normalize quotes, dashes, whitespace, `[brackets]`, and `…` ellipses (split on ellipses, match each fragment in order). rapidfuzz `partial_ratio` against opinion text; ≥95 = pass, 80–95 = warning (near-miss, show diff), <80 = fail | 1 opinion fetch (cached) |
| C4 | **Proposition support** | Claim = the sentence the citation supports, plus any explanatory parenthetical. bm25s top-k (k=5) passages from the opinion → NLI cross-encoder: entail ≥0.8 → pass, contradiction ≥0.8 → fail, otherwise → LLM judge | NLI local; LLM only for uncertain |
| C5 | Pinpoint *(stretch)* | Check that the pin page exists in the opinion's star pagination | — |

### LLM judge contract (C4)
- Input: claim, citation, top-k passages with IDs. **Never** the whole document.
- Output (JSON schema enforced): `{label: supports|contradicts|not_addressed, passage_id, evidence_quote, rationale}`.
- `evidence.py` verifies that `evidence_quote` appears verbatim (after normalization) in the cited passage. If it doesn't, the label is downgraded to `unknown`. This is the "checker cannot hallucinate" guarantee; count downgrades in eval output.

### Verdict rules
- `problem`: C1 not found; **or** C3 fail; **or** C4 contradicts / not_addressed with verified evidence; **or** C2 name mismatch with similarity < 0.5 (likely wrong case at a real cite).
- `warning`: C2 partial mismatch (year/court off, name 0.5–0.8); C3 near-miss; C1 ambiguous.
- `verified`: C1 found, C2 ok, and every check that ran passed with verified evidence.
- `unverifiable`: unknown reporter, opinion text unavailable, rate budget exhausted, or evidence failed verification.
- `not_checked`: statutes and other non-case citations.

Short cites / `Id.` / `supra` inherit the resolution of the full cite they point to (eyecite `resolve_citations`); their own quotes and propositions are still checked.

Map these checks to LePhantomCite's five hallucination categories at M0 and record the mapping in DECISIONS.md. Don't guess the categories; read the paper.

---

## 6. API

Base: `https://<space>.hf.space/v1`

### `POST /checks`
```json
{
  "paragraphs": [{"id": "p12", "text": "...", "location": "body|footnote"}],
  "options": {"depth": "fast|full", "privacy_mode": false}
}
```
→ `202 {"check_id": "chk_...", "citation_count": 42}`

- `depth=fast`: C1+C2 only. `full`: C1–C4.
- Max 200k characters per request. Text is processed in memory and **never persisted**. Only citation strings, resolved IDs, and opinion text (public) are cached.

### `GET /checks/{id}/events` (SSE)
Events: `citation` (one result object), `progress` `{done, total}`, `budget` `{courtlistener_remaining, degraded: bool}`, `done` (summary), `error`.

### Citation result object
```json
{
  "id": "c7",
  "paragraph_id": "p12",
  "matched_text": "925 F.3d 1339",
  "full_text": "Varghese v. China Southern Airlines Co., 925 F.3d 1339 (11th Cir. 2019)",
  "kind": "full|short|id|supra|statute|other",
  "resolves_to": "c3",
  "resolved": {"cluster_id": 0, "case_name": "", "court": "", "date_filed": "", "url": ""},
  "verdict": "verified|warning|problem|unverifiable|not_checked",
  "findings": [
    {"check": "existence|metadata|quote|proposition|pinpoint",
     "status": "pass|fail|unknown",
     "summary": "No case at 925 F.3d 1339",
     "evidence": {"snippet": "", "source_url": "", "verified": true},
     "stage": "deterministic|nli|llm",
     "confidence": 0.0}
  ]
}
```

### `GET /health` · `GET /budget`
Budget shows remaining CourtListener allowance and whether the server is in degraded mode.

### Abuse protection
The server uses one shared CourtListener token, so: per-IP limits (10 checks/hour), request size cap, and a CORS allow-list (Pages origin, `https://localhost:3000`, Office web origins as needed).

---

## 7. Word add-in details

### 7.1 Reading text
`Word.run` → `body.paragraphs.load("items/text")` → send `[{id: index, text}]`. Keep a map from paragraph index to the `Word.Paragraph` proxy for jumping back.

### 7.2 Anchoring findings
- For each citation: `paragraph.search(matched_text, {matchCase: true})`. Search strings are capped at 255 characters, so search on `matched_text` (the reporter cite), not the full case name. If there are multiple hits in a paragraph, pick by order of occurrence.
- Wrap each found range in a content control (`tag = "brieflint:<check_id>:<citation_id>"`) so it can be found again after the user edits.
- Highlight by verdict (problem = red-ish, warning = yellow). Provide **Clear highlights**.
- Comments: `range.insertComment(text)` (requires WordApi 1.4; check with `Office.context.requirements.isSetSupported`; hide the button if unsupported).

### 7.3 Footnotes (stretch, M6)
Briefs put a lot of citations in footnotes. If WordApi 1.5 is supported, read `body.footnotes` and send them with `location: "footnote"`. Otherwise show "footnotes not checked" in the summary. Never silently skip them.

### 7.4 UI
Fluent UI v9; looks native in light and dark Office themes. States: idle, checking (streaming progress), done, degraded (budget banner), error. All UI text is plain-English legal-user copy, no ML jargon ("Quote not found in opinion", not "NLI contradiction 0.83").

---

## 8. Rate limits and degradation

CourtListener lowered its default free API limits in 2026 (third-party trackers report roughly 5/min, 50/hr, 125/day; **verify on your account's Usage API at M0** and set them in env). Design for scarcity:

1. **One citation-lookup request per document** (batch up to 250 citations).
2. **Opinion fetches are the expensive part.** Cache forever in Turso (keyed by cluster ID). Fetch only for citations that have quotes or propositions to check, de-duplicated across the document.
3. **Token buckets** mirror the configured limits. When the budget would be exceeded: finish C1/C2 for everything, then mark remaining C3/C4 as `unverifiable` with the reason "Checking limit reached. Try again later" and emit a `budget` event.
4. Apply for the free **EDU membership** (you're a student) on day 0 and record the granted limits.
5. Respect `Retry-After`; exponential backoff with jitter; never retry 4xx except 429.

---

## 9. Evaluation (the headline of the README)

### Data
- **LePhantomCite** from Princeton POLARIS: paper "Who Checks the Citations? Benchmarking Legal Hallucination Detection" (arXiv 2606.21155); code at `github.com/princeton-polaris-lab/legal-hallucination-agent`; dataset linked from the project site. Check the license before redistributing anything; keep the data in `eval/data/` (gitignored).
- **Fixtures**: 3 hand-built briefs in `backend/tests/fixtures/`:
  1. A short excerpt built around the fake citations from *Mata v. Avianca* (e.g., *Varghese v. China Southern Airlines*); check the case names and cites against the court's order.
  2. A clean excerpt with real cites and exact quotes.
  3. Real cites with one altered quote and one misattributed proposition.

### Harness (`eval/run_benchmark.py`)
- Resumable (writes per-item results to Turso/JSONL; reruns skip completed items), because free quotas reset daily.
- Stratified subset first (e.g., 200 excerpts across all categories); full set if the EDU limits allow.
- Records: per-item predictions, stage that decided, CourtListener requests, LLM tokens, latency.

### Metrics
- Recall per hallucination category; **false-positive rate on clean citations** (the number lawyers care about most).
- Excerpt-level accuracy (any hallucination detected / none).
- Cascade share: % of citations decided at deterministic / NLI / LLM stages.
- Evidence-verification downgrades (how often the LLM judge's evidence failed verification).
- p50/p95 latency per citation; CourtListener requests and LLM tokens per 100 citations.

### Ablations
1. Existence only (≈ what CourtListener alone gives).
2. + metadata. 3. + quote fidelity. 4. + NLI. 5. + LLM judge (full).

Compare against the paper's reported baselines **using their published numbers only**. Never invent comparison figures; if a number can't be sourced, leave the cell blank.

---

## 10. Security and privacy
- No document text in logs, DB, or error reports. Log citation counts, timings, verdict counts.
- LLM prompts contain only claim sentences and opinion passages (public court text).
- Privacy mode = zero LLM calls; enforced server-side, not just hidden in the UI.
- Secrets only in env / Space secrets; `.env` gitignored; a `.env.example` lists names.
- README section: "What data leaves your machine".

---

## 11. Repo layout
```
brieflint/
├─ CLAUDE.md  SPEC.md  DECISIONS.md  README.md  .gitattributes  .env.example
├─ backend/
│  ├─ pyproject.toml  uv.lock  Dockerfile
│  ├─ src/brieflint/ (api.py, models.py, extract.py, courtlistener.py, ratelimit.py,
│  │                  metadata.py, quotes.py, proposition.py, evidence.py, verdict.py,
│  │                  cache.py, llm.py, cli.py)
│  └─ tests/ (fixtures/, recorded/ CourtListener JSON, test_*.py)
├─ eval/ (run_benchmark.py, report.py, data/ [gitignored], reports/)
├─ addin/  (yo office React+TS; manifest.xml; src/taskpane/)
├─ web/    (playground; imports UI from addin/src/components or a shared package)
└─ .github/workflows/ (ci.yml: ruff, pytest, tsc, eslint, build; deploy.yml)
```

---

## 12. Milestones (7 days)

| # | Day | Goal | Exit check |
|---|---|---|---|
| M0 | ½ | Accounts (CourtListener token + EDU request, Groq, Gemini, Turso, HF, Cloudflare); read the LePhantomCite paper; download the dataset; scaffold repo, CI, DECISIONS D1–D5 | CI green on empty skeleton; real CL limits recorded |
| M1 | 1 | Backend core: extract → C1/C2 → verdicts; cache; rate limiter; `brieflint check file.txt` CLI | Every fake cite in fixture 1 comes back not verified, with a specific reason; fixture 2 has zero problems; tests use recorded responses (DECISIONS D11) |
| M2 | 2 | Add-in skeleton: sideload, read paragraphs, call API, results list, click-to-jump, highlight | Works in Word desktop **and** Word on the web on fixture docs |
| M3 | 3 | Opinion fetch + C3 quote fidelity + short-cite/Id. resolution | Fixture 3 altered quote → `problem` with diff shown |
| M4 | 4 | C4 cascade: bm25s → NLI → LLM judge + evidence verification | Fixture 3 misattributed proposition → `problem`; zero unverified evidence shown in UI |
| M5 | 5 | Eval harness, subset run, ablations, results table | README results table generated from `eval/reports/` |
| M6 | 6 | SSE streaming, Word comments, privacy mode, footnotes (if supported), playground, deploy (Spaces + Pages + public manifest URL) | A stranger can sideload from the README in <5 min; playground live |
| M7 | 7 | README (problem stats, GIF, architecture, results, limitations, data handling), 2-min demo video (optional), buffer | Fresh-clone setup works on Windows from the README alone |

**Cut order if behind:** C5 → footnotes → playground → Word comments (keep highlights) → LLM judge (NLI-only C4 still ships).

---

## 13. Risks
| Risk | Mitigation |
|---|---|
| CourtListener limits too low for eval | EDU membership; aggressive caching; stratified subset; resumable runs |
| Opinion text missing for some clusters | `unverifiable` with a clear reason; report coverage % in eval |
| NLI weak on legal language | Cascade to the LLM judge; report per-stage accuracy honestly |
| Word API differences web vs desktop | Requirement-set checks; test both at M2, not M6 |
| HF Space cold starts | `/health` warm-up ping from the pane on open; show "waking server" state |
| Over-claiming | Disclaimer; `unverifiable` is a first-class verdict; "not a citator" in README |

---

## 14. Definition of done
- Public repo, CI green, MIT license.
- Deployed backend + add-in manifest URL + playground URL in README.
- Benchmark results with ablations and limitations, reproducible with one command.
- DECISIONS.md lists every departure from this spec.
