# DECISIONS

An entry here overrides the SPEC text it names (see CLAUDE.md, "Source of truth").
Format: `D<n>: title · context · decision · status: Open | Review | Approved`.

---

## D1: Add-in-only XML manifest, not the unified JSON manifest

- **Context:** SPEC §4 (Manifest row) and CLAUDE.md say Word on the web cannot sideload the unified JSON manifest, so the XML manifest is used on purpose. Brieflint must run on Word desktop (Windows) **and** Word on the web (SPEC §2, M2 exit check). The Yeoman generator (`generator-office`) offers both: `yo office react <name> word xml|json`.
- **Decision:** Use the add-in-only XML manifest (`addin/manifest.xml`, `VersionOverridesV1_0`, host `Document`). It was generated with `yo office react Brieflint word xml --ts`. `npx office-addin-manifest validate manifest.xml` reports "The manifest is valid." Revisit only if Microsoft documents unified-manifest sideloading for Word on the web.
- **Not yet verified here:** sideloading on Word on the web and on desktop. That is the M2 exit check.
- **Status:** Review

## D2: CourtListener limits, as documented and as measured

- **Context:** SPEC §8 quotes third-party trackers ("roughly 5/min, 50/hr, 125/day") and asks us to verify on the account's Usage API at M0.
- **What the docs say** (CourtListener REST v4):
  - [overview](https://wiki.free.law/c/courtlistener/help/api/rest/v4/overview): auth header is `Authorization: Token <token>`. Default limits are "5 requests per minute, 50 requests per hour, and 125 requests per day", on rolling windows, all enforced at once.
  - [Citation Lookup](https://wiki.free.law/c/courtlistener/help/api/rest/v4/citation-lookup): throttled to **60 valid citations per minute**. That limit counts citations, not requests. A request can look up at most **250 citations**, and text requests can hold at most **64,000 characters**.
  - [API Usage](https://wiki.free.law/c/courtlistener/help/api/rest/v4/api-usage): `GET /api/rest/v4/api-usage/` returns `current_usage` rows (`scope`, `rate`, `used`, `limit`, `remaining`, `window_seconds`, `reset_at`, `blocked`), `historical_usage` and `membership`. It lists these scopes:

    | scope | default limit |
    |---|---|
    | `user` | 5/min, 50/hour, 125/day |
    | `citations` | 60/min |
    | `fetch` | 30/min |
    | `api_usage` | 10/min, 120/hour; a membership cannot raise this |

    Each citation-lookup request **also uses one request** from the `user` quota.
  - Ordinary 429 responses carry `Retry-After`. Citation Lookup 429s do **not**: they put a `wait_until` ISO-8601 time in the body. No `X-RateLimit-*` headers are documented.
  - Membership or EDU limits: no numbers are published. The account's real limits show up in `current_usage` and `membership.level`.
- **Measured on our account:** _pending._ Run `cd backend && uv run python scripts/cl_usage.py` and paste the output here and into `.env.example`. Until then `.env.example` holds the documented defaults above, labelled as unmeasured.
- **Decision (proposed):**
  1. `ratelimit.py` keeps separate buckets for `user` (per minute, hour and day) and `citations` (per minute, counted in citations).
  2. The bucket sizes come from env, never from hard-coded values.
  3. The rate-limit layer honours both `Retry-After` and the `wait_until` body field.
  4. For Citation Lookup, send only the extracted citation strings, never document text. This keeps us far under the 64k-character cap. SPEC §6 allows 200k characters per request, so sending the whole document would not fit anyway.
- **Consequences for SPEC §8:**
  - "One citation-lookup request per document" still holds for documents with 60 or fewer citations.
  - Above 60 citations, the 60 citations/min throttle means a 250-citation batch can't all resolve within one minute. M1 must check how CourtListener reports throttled citations inside a batch (per-citation `status` 429?) and either wait or degrade.
  - The 125/day `user` limit is far too low for the benchmark (≈4,500 citations, plus opinion fetches). That makes the EDU membership and caching critical for M5.
- **Status:** Open (waiting for the measured numbers)

## D3: LePhantomCite, and how its categories map to checks C1–C5

- **Source:** Liu, Stammbach, Henderson, "Who Checks the Citations? Benchmarking Legal Hallucination Detection", arXiv [2606.21155](https://arxiv.org/abs/2606.21155) (v3, 4 Oct 2026). The paper is CC BY 4.0.
- **Dataset:** [`ai-law-society-lab/Legal_Phantom_Citation`](https://huggingface.co/datasets/ai-law-society-lab/Legal_Phantom_Citation) on Hugging Face.
  - License: **CC BY 4.0** (dataset card and HF metadata). The card says the source briefs are public-domain U.S. court documents. The holdings subset comes from Dahl et al. (2024), which the card asks users to cite too.
  - Access: not gated and public as of 2026-12-14, so no login is needed.
- **Code:** <https://github.com/princeton-polaris-lab/legal-hallucination-agent> has **no license file** (LICENSE returns 404). Treat it as all rights reserved: read it, but don't copy code from it.
- **Download:** we pin the revision we evaluate on. Data goes only into `eval/data/`, which is gitignored, and we never redistribute it.
  ```
  uv run --project backend --with huggingface_hub hf download ai-law-society-lab/Legal_Phantom_Citation \
    eval.jsonl aux_train.jsonl README.md updates/source_brief_errors.jsonl \
    --repo-type dataset --revision 94d0c456dd89c7aaba253664b02d9bc4b9a5b70b --local-dir eval/data/lephantomcite
  ```
  - Format: JSONL with fields `filename`, `text`, `citations_in_segment` (list), `list_hallucinations` (dict, span → label) and `list_hallucination_types` (dict, citation → list of labels).
- **The five categories**, verbatim from paper §3.1 (Table 1 uses the same names, except "Mismatched case name"):

  | Paper category | Dataset label | Definition (paper §3.1, verbatim) |
  |---|---|---|
  | Non-existent citation | `non_existent_citation` | "The citation does not correspond to any real case." |
  | Case name mismatch | `case_name_mismatch` | "The reporter citation and case name refer to two different real cases." |
  | Incorrect pincite | `wrong_pincite` | "The citation refers to the correct case, but the cited page number does not support the quoted language or proposition." |
  | Verbatim misquote | `misquote` | "The exact quoted language does not appear in the cited case." |
  | Content misrepresentation | `content_misrepresentation` | "A cited case exists but does not support the proposition for which it is cited." |

  The paper says the categories can overlap, but each injected citation carries only one type. The dataset also has an `optional` label for errors in the source brief itself. Those are "neither rewarded nor penalized".
- **Counts** of hallucinated citations, from our own count of the pinned files:

  | Category | aux_train | eval | total |
  |---|---|---|---|
  | Non-existent citation | 126 | 32 | 158 |
  | Case name mismatch | 126 | 63 | 189 |
  | Incorrect pincite | 124 | 53 | 177 |
  | Verbatim misquote | 127 | 42 | 169 |
  | Content misrepresentation | 285 | 131 | 416 |
  | **Total** | **788** | **321** | **1,109** |

  - Our counts agree with the dataset card.
  - The paper (Figure 6) says 167 misquotes and 1,107 in total. The 2 extra misquotes come from the dataset's post-publication update log (`updates/source_brief_errors.jsonl`).
  - Splits: `eval` has 390 rows, the paper's test set; `aux_train` has 910 rows, which the card says is "not used in the paper" and "may be noisier".
- **Mapping (proposed):**

  | Category | Brieflint check | Expected verdict | v1 coverage |
  |---|---|---|---|
  | Non-existent citation | C1 existence | `problem` (not found) | Yes. **Possible gap:** the project site says these cites' "reporter volume, abbreviation, or page number contain implausible values". In the eval file we saw cites such as `982 N.E.4th 701` and `475 F.6th 972`. If CourtListener reports these as an unknown reporter, SPEC §5 makes them `unverifiable`, which would score as a miss. At M1, measure how often this happens; if it's common, consider treating a well-formed cite whose reporter series doesn't exist as `problem`. |
  | Case name mismatch | C2 metadata | `problem` (name similarity < 0.5) | Yes |
  | Incorrect pincite | C5 pinpoint (stretch) | `problem` / `warning` | **No** in v1: C3/C4 search the whole opinion, so a wrong pin page passes. This is 177 of 1,109 (16%). Report recall ≈ 0 honestly, or promote C5 out of stretch. |
  | Verbatim misquote | C3 quote fidelity | `problem` (< 80) or `warning` (80–95) | Yes. Per the card, misquotes are often one or two words swapped for synonyms, so the warning band matters. |
  | Content misrepresentation | C4 proposition | `problem` (contradicts / not addressed, with verified evidence) | Yes (full depth only; not in `fast`) |

- **Evaluation protocol:**
  - Headline numbers come from the `eval` split (390 rows), so they compare with the paper.
  - `aux_train` is only for tuning thresholds, never for reported numbers.
  - `optional` spans are excluded from scoring.
  - A citation counts as "detected" when its verdict is `problem` or `warning`.
  - `unverifiable` counts as not detected for recall, and as not a false positive for FPR. We report it separately.
- **Baselines:** the paper's baselines are LLM agents (GPT-5, GPT-OSS-120B, Qwen3-8B, Qwen3.6-27B, Gemini-2.5-flash, agentic and not) plus Claude Code (Opus 4.8); see Table 2 and Table 8 (recall by type). CourtListener lookup alone is **not** one of them; it is a tool the agents use. Our "existence only" ablation is our own number and is not a paper baseline.
- **Status:** Review (both coverage gaps need your call)

## D4: Hosting: HF Spaces (Docker) + Cloudflare Pages + Turso

- **Context:** SPEC §4 wants free tier only, HTTPS for the add-in, enough RAM for an in-process NLI model, and a cache that survives restarts.
- **Decision:**
  - **Backend:** Hugging Face Spaces, Docker SDK, free CPU. `backend/Dockerfile` uses `python:3.12-slim` and installs from `uv.lock` with `uv sync --frozen --no-dev`. It runs as uid 1000 (a Spaces requirement) and serves on port 7860.
    - Tested locally at M0: the image builds, `id` shows `uid=1000(user)`, and `GET /health` on the container returns `{"status":"ok","version":"0.1.0"}`.
    - Secrets go in Space secrets, under the names in `.env.example`.
    - Idle Spaces sleep, so the pane pings `/health` on open.
  - **Static:** Cloudflare Pages for add-in assets, the public `manifest.xml` and the playground. It gives HTTPS and preview deploys per PR. The production manifest swaps `https://localhost:3000` for the Pages origin at build time (M6).
  - **DB/cache:** Turso (libSQL) for resolved citations, opinion text (public) and eval runs. It never stores document text.
  - `deploy.yml` is deferred to M6.
- **Status:** Review

## D5: Python tooling: uv, FastAPI, Python 3.12, no MSVC-build dependencies

- **Context:** The dev machine runs Windows with no MSVC, and CI runs on Linux (SPEC §4, CLAUDE.md).
- **Decision:**
  - Use **uv** for everything: `uv.lock` is committed, and CI runs `uv sync --locked`.
  - Python is pinned to `>=3.12,<3.13`, with the hatchling build backend.
  - The stack is **FastAPI** + uvicorn + Pydantic v2 + httpx, and tests use pytest + pytest-asyncio + respx.
  - **ruff** does both lint and format (line length 100; rules E, F, W, I, UP, B, SIM, ANN).
  - The CLI uses `argparse`, so it adds no dependency.
  - Dependencies are added in the milestone that needs them (eyecite at M1, rapidfuzz at M3, bm25s and transformers at M4). Each new dependency must install from a wheel on Windows / Python 3.12 without a compiler. If one doesn't, flag it and pick an alternative before adding it.
- **Note:** FastAPI's `TestClient` prints a Starlette deprecation warning recommending `httpx2`. Ignored for now; revisit when Starlette drops httpx.
- **Status:** Review

## D6: `done` event and error payload shapes (filling in SPEC §6)

- **Context:** SPEC §6 names the SSE events `done` (summary) and `error`, but doesn't define their fields.
- **Decision:**
  - `done` carries `CheckSummary` with `citations`, `verified`, `problems`, `warnings`, `unverifiable` and `not_checked`, matching the SPEC §3 summary bar. It also has `footnotes_checked: bool`, so the pane can say "footnotes not checked" (SPEC §7.3).
  - `error` carries `{message}`.
  - Both are defined in `models.py` and `addin/src/api/types.ts`.
- **Status:** Review
