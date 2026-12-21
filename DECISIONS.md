# DECISIONS

An entry here overrides the SPEC text it names (see CLAUDE.md, "Source of truth").
Format: `D<n>: title · context · decision · status: Open | Review | Approved`.

---

## D1: Add-in-only XML manifest, not the unified JSON manifest

- **Context:** SPEC §4 (Manifest row) and CLAUDE.md say Word on the web cannot sideload the unified JSON manifest, so the XML manifest is used on purpose. Brieflint must run on Word desktop (Windows) **and** Word on the web (SPEC §2, M2 exit check). The Yeoman generator (`generator-office`) offers both: `yo office react <name> word xml|json`.
- **Decision:** Use the add-in-only XML manifest (`addin/manifest.xml`, `VersionOverridesV1_0`, host `Document`). It was generated with `yo office react Brieflint word xml --ts`. `npx office-addin-manifest validate manifest.xml` reports "The manifest is valid." Revisit only if Microsoft documents unified-manifest sideloading for Word on the web.
- **Not yet verified here:** sideloading on Word on the web and on desktop. That is the M2 exit check.
- **Status:** Approved (2026-12-14)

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
- **Measured on our account (2026-12-14)** with `cd backend && uv run python scripts/cl_usage.py`. Membership: none on file (free tier). Every row the endpoint returned matches the documented default:

    | scope | measured limit | used at measurement |
    |---|---|---|
    | `user` | 5/min, 50/hour, 125/day | 0 |
    | `citations` | 60/min | 0 |
    | `fetch` | 30/min | 0 |
    | `api_usage` | 120/hour | 2 |

  - The endpoint returned **no** `api_usage` per-minute row, so the documented 10/min for that scope is unconfirmed. It doesn't matter for Brieflint, which calls that endpoint only from the script.
  - Historical usage: 0 requests over the last 15 days.
  - `.env.example` carries these values, labelled as measured. Run the script again if the account gets a membership (EDU request pending).
- **Decision (proposed):**
  1. `ratelimit.py` keeps separate limits for `user` (per minute, hour and day) and `citations` (per minute, counted in citations). **Changed at M1:** these are exact sliding windows, not token buckets. Continuously refilling buckets let 9 requests through in a rolling minute (limit 5) and 60 in an hour (limit 50), which most likely explains the 5 extra requests in the first probe run. There is a regression test for it.
  5. Lookups are batched across documents (`pipeline.run_checks`): one Citation Lookup per ≤60 unique cache misses, never one per document. There is a test with a request count.
  2. The bucket sizes come from env, never from hard-coded values.
  3. The rate-limit layer honours both `Retry-After` and the `wait_until` body field.
  4. For Citation Lookup, send only the extracted citation strings, never document text. This keeps us far under the 64k-character cap. SPEC §6 allows 200k characters per request, so sending the whole document would not fit anyway.
- **Consequences for SPEC §8:**
  - "One citation-lookup request per document" still holds for documents with 60 or fewer citations.
  - Above 60 citations, the 60 citations/min throttle means a 250-citation batch can't all resolve within one minute. M1 must check how CourtListener reports throttled citations inside a batch (per-citation `status` 429?) and either wait or degrade.
  - The 125/day `user` limit is far too low for the benchmark (≈4,500 citations, plus opinion fetches). That makes the EDU membership and caching critical for M5.
- **Status:** Review (limits measured 2026-12-14; the per-citation 429 behaviour inside a batch gets checked at M1)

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
- **Mapping:**

  | Category | Brieflint check | Expected verdict | v1 coverage |
  |---|---|---|---|
  | Non-existent citation | C1 existence | `problem` (not found) | Yes. The project site says these cites' "reporter volume, abbreviation, or page number contain implausible values" (e.g. `982 N.E.4th 701`, `475 F.6th 972` in the eval file). **Decided (2026-12-14):** a fake reporter series must **not** end up `unverifiable`, and must not be silently dropped either. A well-formed volume–reporter–page cite whose series doesn't exist is a `problem`. The mechanism is D7. At M1 we measure on a 50-item sample how many of these cites eyecite misses or CourtListener calls an unknown reporter. |
  | Case name mismatch | C2 metadata | `problem` (name similarity < 0.5) | Yes |
  | Incorrect pincite | C5 pinpoint (stretch) | `problem` / `warning` | **No** in v1: C3/C4 search the whole opinion, so a wrong pin page passes. This is 177 of 1,109 (16%). **Decided (2026-12-14):** out of v1 scope; C5 stays a stretch goal. The README reports this category's measured recall as it comes out (expected near zero) and explains why. It is not left out of the table. |
  | Verbatim misquote | C3 quote fidelity | `problem` (< 80) or `warning` (80–95) | Yes. Per the card, misquotes are often one or two words swapped for synonyms, so the warning band matters. |
  | Content misrepresentation | C4 proposition | `problem` (contradicts / not addressed, with verified evidence) | Yes (full depth only; not in `fast`) |

- **Evaluation protocol:**
  - Headline numbers come from the `eval` split (390 rows), so they compare with the paper.
  - `aux_train` is only for tuning thresholds, never for reported numbers.
  - `optional` spans are excluded from scoring.
  - A citation counts as "detected" when its verdict is `problem` or `warning`.
  - `unverifiable` counts as not detected for recall, and as not a false positive for FPR. We report it separately.
- **Baselines:** the paper's baselines are LLM agents (GPT-5, GPT-OSS-120B, Qwen3-8B, Qwen3.6-27B, Gemini-2.5-flash, agentic and not) plus Claude Code (Opus 4.8); see Table 2 and Table 8 (recall by type). CourtListener lookup alone is **not** one of them; it is a tool the agents use. Our "existence only" ablation is our own number and is not a paper baseline.
- **Status:** Approved (2026-12-14). The two coverage gaps are decided above; the fake-reporter mechanism is D7.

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
- **Status:** Approved (2026-12-14)

## D5: Python tooling: uv, FastAPI, Python 3.12, no MSVC-build dependencies

- **Context:** The dev machine runs Windows with no MSVC, and CI runs on Linux (SPEC §4, CLAUDE.md).
- **Decision:**
  - Use **uv** for everything: `uv.lock` is committed, and CI runs `uv sync --locked`.
  - Python is pinned to `>=3.12,<3.13`, with the hatchling build backend.
  - The stack is **FastAPI** + uvicorn + Pydantic v2 + httpx, and tests use pytest + pytest-asyncio + respx.
  - **ruff** does both lint and format (line length 100; rules E, F, W, I, UP, B, SIM, ANN).
  - The CLI uses `argparse`, so it adds no dependency.
  - Dependencies are added in the milestone that needs them (eyecite, rapidfuzz and libsql at M1, bm25s and transformers at M4). rapidfuzz moved from M3 to M1 because C2's case-name similarity needs it; libsql is Turso's official client. Both install from cp312 wheels on Windows and manylinux (checked in `uv.lock`). Each new dependency must install from a wheel on Windows / Python 3.12 without a compiler. If one doesn't, flag it and pick an alternative before adding it.
- **Note:** FastAPI's `TestClient` prints a Starlette deprecation warning recommending `httpx2`. Ignored for now; revisit when Starlette drops httpx.
- **Status:** Approved (2026-12-14)

## D6: `done` event and error payload shapes (filling in SPEC §6)

- **Context:** SPEC §6 names the SSE events `done` (summary) and `error`, but doesn't define their fields.
- **Decision:**
  - `done` carries `CheckSummary` with `citations`, `verified`, `problems`, `warnings`, `unverifiable` and `not_checked`, matching the SPEC §3 summary bar. It also has `footnotes_checked: bool`, so the pane can say "footnotes not checked" (SPEC §7.3).
  - `error` carries `{message}`.
  - Both are defined in `models.py` and `addin/src/api/types.ts`.
- **Status:** Approved (2026-12-14)

## D7: Detect fake reporter series that eyecite drops (overrides SPEC §5 "unknown reporter → unverifiable" for these cites)

- **Context:** D3 decided that fake reporter series must be reported as `problem`, not `unverifiable` and not dropped. A probe on 2026-12-14 (eyecite 2.7.8, reporters-db 3.2.70, scratch env, not yet a repo test) showed:
  - `982 N.E.4th 701` and `475 F.6th 972`: eyecite returns **no citation at all**, so nothing reaches C1. They would vanish from the results.
  - `9999 F.3d 12` (real series, impossible volume) and `925 F.4th 1339 (11th Cir. 2015)` (real series, year before the series began): eyecite extracts both normally.
  - reporters-db records only a **start/end date** for each edition (e.g. F.4th: 2021-01-01 to present). It has **no volume ranges**, so "volume out of range" can't be checked from reporters-db alone.
- **Decision:**
  1. **Detection pass** in `extract.py`, run after eyecite. A regex finds `<volume> <reporter-like token> <page>` shapes that eyecite did not match. It fires **only on case-citation shapes**:
     - a case name with "v." (or "In re" / "Ex parte") before it, or a parenthetical with a year after it;
     - it skips any span overlapping a citation eyecite already found, of any class;
     - it skips statutes, regulations and session laws (`U.S.C.`, `C.F.R.`, `Stat.`, `Pub. L.`, state codes, `§`), WL/LEXIS cites (`2019 WL 123`, `2019 U.S. Dist. LEXIS 123`), and journal or law abbreviations known to eyecite's bundled data.
     - A test runs the pass on fixture 2 and expects **zero hits**. The 50-item LePhantomCite run also reports how many **clean** citations the pass flags.
  2. If the reporter token, after normalising spacing and periods, is not a reporter, variation or edition in reporters-db, the citation gets `kind: "full"`, an existence finding `fail`, and the verdict **`problem`**: "No such reporter: N.E.4th".
  3. **Real series, year outside the edition's date range, with a 1-year grace period at each end.** The grace period keeps late-decided and late-published cases from being flagged. This is a `problem`:
     - before the start: "This reporter series began in 2021, so a 2015 case can't appear in it."
     - after the end: "This reporter series ended in 1924, so a 1950 case can't appear in it."

     The years come from reporters-db. The check applies to eyecite-extracted cites too (e.g. `925 F.4th 1339 (11th Cir. 2015)`).
  4. **Real series, impossible volume, plausible year** (e.g. `9999 F.3d 12`): no local check is possible (no volume data). The cite goes to Citation Lookup; a 404 "not found" is already `problem` under SPEC §5.
  5. CourtListener "unknown reporter" (HTTP 400 per citation) for a series that **is** in reporters-db stays `unverifiable`. The series is real and CourtListener just doesn't cover it.
  6. These checks run before Citation Lookup, so fake series never use up CourtListener budget.
- **Risk:** false positives from unusual but real abbreviations (regional or specialty reporters, typos). The fixture-2 "zero problems" check plus the 50-item LePhantomCite sample measure this. If it fires on real cites, I'll narrow the regex and report back.
- **Status:** Approved (2026-12-14), with the false-positive guards and the 1-year grace period above.

### D7 amendment A1: date-range check off by default (measured)

- **Context:** this was measured offline on all of LePhantomCite `aux_train` (910 rows; D3 allows it for tuning) on 2026-12-14, with no API calls. Labelled clean cites: 2,399. Labelled non-existent cites: 126.

  | D7 part | fake cites caught | clean cites flagged |
  |---|---|---|
  | Shape pass ("No such reporter") | 119 / 126 | 0 / 2,399 |
  | Date check as approved (eyecite year, both bounds) | 0 | 15 |
  | Date check, year from the cite's own parenthetical, both bounds | 0 | 14 |
  | Date check, year from the parenthetical, start bound only | 0 | 5 |

- **Why the date check misfires:**
  - **reporters-db's dates are wrong for some series.** `F. Supp.` is listed as ending in 1988 (it ran to 1998), `F. Supp. 2d` as starting in 1988, `F.R.D.` as starting in 2001 and `Mass.` as starting in 1867.
  - **eyecite can attach a neighbouring cite's year** in string cites. For example, it attached 1821 to `134 U.S. 1 (1890)`.
  - **U.S. Reports volumes 1–90** (1790–1874) are dated from 1875 in reporters-db.
- **Decision (proposed):**
  1. The date check is **off by default** (`existence.DATE_CHECK_ENABLED = False`). The code, the approved wording and the 1-year grace period stay, along with tests that run with it switched on.
  2. When on, it skips U.S. volumes ≤ 90.
  3. Independently of the date check, a cite's year now comes from the parenthetical right after it when there is one. C2's year comparison uses it too.
  4. Real-series fakes (e.g. `9999 F.3d 12`) are left to Citation Lookup, which reports them as not found (`problem`).
- **Alternative if you want the date check:** a small, hand-checked table of start years for modern series only (F.3d 1993, F.4th 2021, F. Supp. 3d 2014, …), each with a source. That's not worth it on this evidence: it caught 0 fakes.
- **Status:** Approved (2026-12-14)

## D8: What "verified evidence" means for C1/C2 (interpreting SPEC §5 and CLAUDE.md "evidence-or-nothing")

- **Context:** CLAUDE.md says never return `verified`/`pass` unless `evidence.py` has string-verified a snippet against the fetched opinion text. C1 (existence) and C2 (metadata) don't fetch opinion text; `depth=fast` is C1+C2 only (SPEC §6), and SPEC §5 still allows `verified` when "C1 found, C2 ok".
- **Decision:**
  1. For C1/C2, the evidence is the **CourtListener record we fetched**: the cluster's case name and filing date, with its URL. `evidence.make_evidence` string-verifies the snippet against that record. A C1/C2 `pass` without verified evidence becomes `unknown`.
  2. `verdict.py` returns `verified` only if the existence evidence is verified.
  3. Opinion-text evidence starts at M3 (C3) and M4 (C4).
  4. The source text of a record is its string values (`evidence.record_text`), not `json.dumps`. JSON escaping made `Harbour Pointe Homeowners Ass\x92n` fail verification against its own record.
- **Status:** Approved (2026-12-14)

## D9: Ambiguous Citation Lookup results (300) are resolved by case name (refines SPEC §5 "C1 ambiguous → warning")

- **Context:**
  - `92 F.3d 1074` (the fake "Hyatt v. N. Cent. Airlines" in Mata) comes back 300 with four clusters: Grilli v. Metropolitan Life (twice), Wyatt v. Fetner, and Wyatt ex rel. Rawlins v. Rogers.
  - None of them is the case the brief names, but SPEC §5 made every 300 a `warning`.
- **Decision:** run C2 name matching against every candidate.
  - **Exactly one candidate ≥ 0.8:** resolve to it. C1 passes ("matched by case name; N cases share this citation") and C2 runs on it.
  - **Every candidate < 0.5:** `problem`, with the message "No case by this name at this citation. CourtListener lists: …".
  - **Otherwise** (several match, only a partial match, or no case name in the brief): stays `warning`.
  - There is a unit test for each branch in `tests/test_checks.py`.
- **Measured on the 152 clean probe cites** (offline replay from the cache):
  - 1 of 13 ambiguous cites resolves correctly (Leigh v. Warner Brothers).
  - 11 stay `warning`, mostly because CourtListener lists one case as 2–3 clusters (opinion plus amended opinion, e.g. United States v. McCoy ×3). D10-P5 would fix that.
  - **1 new false positive:** `866 F.2d 717`, National Grain & Feed Ass'n v. OSHA. eyecite cut the name to "Feed Ass� v. OSHA", and "OSHA" doesn't match "Occupational Safety & Health Administration", so every candidate scores below 0.5. D10-P4 would fix that.
- **Status:** Approved (2026-12-15). The National Grain & Feed Ass'n false positive is fixed by D10-P4.

## D10: Fixes for false alarms on clean citations

- **Data:**
  - Source: `eval/reports/m1_clean_breakdown.json`, an offline replay of the probe sample (152 clean cites, `aux_train`) with D9 and the D8 evidence fix applied.
  - Not verified: 64, made up of 16 `problem`, 17 `warning`, 27 `unverifiable` and 4 missed by extraction.
  - The CourtListener record has no court field (only a docket URL), so the court comparison never ran. Court is the cause of none of these.
- **Proposals:**

  | # | Cause (count) | Proposal | Effect on this sample | Risk |
  |---|---|---|---|---|
  | P1 | 404 on a Westlaw/Lexis cite (10 of 12 `not_found`) | CourtListener doesn't index WL/LEXIS numbers, so a 404 there proves nothing: → `unverifiable` ("Westlaw/Lexis citations can't be checked against CourtListener") | −10 problems | **Fixture 1's two WL fakes (Martinez, Durden) become `unverifiable`**, so the exit check as written would no longer hold for them |
  | P2 | 404 in a reporter CourtListener covers only partly (2: `23 P.R. Offic. Trans. 393`, `78 N.W. 853` (Iowa 1899)) | 404 → `problem` only for reporters with near-complete coverage (U.S., S. Ct., F.–F.4th, F. Supp.–3d, F. App'x); elsewhere → `warning` "Not found on CourtListener" | −2 problems | The allowlist needs a source for each entry; fakes in other reporters drop to `warning` |
  | P3 | eyecite took the wrong case name in a string cite (2 of 3 `name_mismatch`: "Virginia" for Hans v. Louisiana, "Scanlon" for Alden v. Maine) | When eyecite's name has no "v.", use the "X v. Y" right before the cite | −2 problems | Low |
  | P4 | Agency acronyms (OSHA, EPA) | Treat an all-caps word as matching the initials of words in the record name | −1 problem (the D9 false positive), −1 warning (Sierra Club v. EPA) | Low; short acronyms could match by chance |
  | P5 | Duplicate clusters of one case behind a 300 (≈9 of 11 ambiguous) | If every matching candidate has the same normalized name, treat them as one case; pick the one whose year matches the brief | about −9 warnings | Two different same-name cases on one page would merge. C1/C2's claim ("a case by this name is at this cite") still holds |
  | P6 | Year differences (5) | Compare only years taken from the cite's own parenthetical (Brewer has none), and allow ±1 year | −4 warnings | Hides a real 1-year error (Am. Textile v. Donovan cited 1980, decided 1981) |
  | P7 | Markdown `*` in dataset text cuts case names (≈8 names, e.g. "*United States v.* Watson" → "States Watson") | **Eval only:** strip `*` before extraction (`eval/`, not the product) | fewer partial/mismatched names | None for real briefs |
  | — | Short cites whose full cite isn't in the excerpt (27 `unverifiable`) | No change: honest, and not a false positive under D3 | — | — |

- **Probably not clean (dataset or source issues):**
  - `833 F.2d 445`, cited as "United States v. Beros". CourtListener has Diggs v. Owens at 445. I believe Beros is at 833 F.2d 455, which would make this a source-brief typo that isn't in `updates/source_brief_errors.jsonl`. One lookup confirms it; if confirmed, report it to the dataset authors.
  - `452 U.S. 490 (1980)` (Am. Textile Mfrs. v. Donovan): CourtListener says decided 1981. Likely a brief error; our `warning` is right.
  - `423 U.S. 411 (1976)` (United States v. Watson): CourtListener's `date_filed` is 1975-10-06. That looks like the argument date, so this is a CourtListener data issue, not a dataset one.
  - Not case citations, though listed in `citations_in_segment`: `2020 WL 1391973` (an amicus brief), `2016 WL 7667935` (an F.R.B. agency order) and "FRB Interpretive Letter, 1996 WL 473986 (Dec. 20, 2016)", whose year doesn't match its own WL number.
- **Approved 2026-12-15 with these guards (as implemented):**
  - **P1:** a Westlaw/Lexis cite that CourtListener can't find (404) is `unverifiable`, never `problem`, with the message "CourtListener doesn't index Westlaw/Lexis numbers. Check this citation in Westlaw or Lexis."
    - **Limitation:** on the free tier, Brieflint can't show that a Westlaw/Lexis cite is fake. In fixture 1 the two fake WL cites (Martinez, Durden) are now `unverifiable`.
    - A case-name search fallback is on the README stretch list. It isn't built, because it spends the `user` request budget.
  - **P2:** a 404 counts as `problem` only in `existence.WELL_COVERED_REPORTERS`: U.S., F., F.2d, F.3d, F.4th, F. Supp., F. Supp. 2d and F. Supp. 3d. Anywhere else it is a `warning`: "Not found on CourtListener, which doesn't fully cover this reporter. Check this citation in another database."
    - **Source:** Free Law Project, "Scanned case law now on CourtListener" (2026-12-14): "Every opinion published in West's major federal reporters and its regional reporters", plus all Caselaw Access Project data to 2018.
    - **Regional reporters are left out:** CourtListener's scanned-case-law help says "Page numbers from parallel reporters are not included", and `78 N.W. 853` (Iowa 1899) returned 404.
    - **S. Ct., L. Ed. and F. App'x are left out:** no source says they count as "major".
    - **Consequence:** fixture 1's Illinois neutral cite (Shaboon, `2013 IL App (1st) 111279-U`) is now `warning`, not `problem`.
  - **P3:** use the name right before the cite only when eyecite's name has no "v." **and** an "X v. Y" ends at the cite, separated by ", ". The name may not contain another cite or reach into the previous sentence. Tests cover a string cite with Hans v. Louisiana and Alden v. Maine, a cite with no name nearby, and a previous sentence.
  - **P4:** a curated table of agency acronyms (`metadata.AGENCY_ACRONYMS`), then the initials of a run of record words (3+ letters only). Tests include an acronym that must not match an unrelated party (OSHA vs "Ohio State Highway Authority").
  - **P5:** only true duplicates resolve: same normalized name, same `date_filed`, same citations. Candidates that differ in any of these stay `warning`. This sample had no true duplicates.
  - **P6:** a cite's year is taken only from its own parenthetical. A year off by one is a `warning`, never silently `verified`. The ±1 tolerance in the proposal was **not** applied.
  - **P7:** in eval only, `*` is stripped from the dataset text before extraction.
  - **Beros:** one lookup (2026-12-15, 1 request, 0 429s, 0 retries) confirmed United States v. Beros is at 833 F.2d **455**. The brief's 445 is a source typo, recorded in `eval/README.md` as a dataset labelling error. Flagging it is correct, not a false positive.
- **Result on the 152 clean probe citations** (`eval/reports/m1_clean_breakdown.json`, replayed from cache, 0 requests):

  | | problem | warning | unverifiable | missed by extraction |
  |---|---|---|---|---|
  | Probe run (M1 code before D9) | 15 | 19 | 28 | 4 |
  | After D9 + evidence fix | 16 | 17 | 27 | 4 |
  | After D10 | **1** (Beros: a real source-brief typo) | 18 | 37 | 4 |

  - "unverifiable" rose by 10: those are the Westlaw cites (P1), moved out of "problem".
  - What remains: 12 ambiguous cites (CourtListener lists one case as several decisions, which P5's guard keeps as `warning`), 2 not found outside covered reporters, 4 year or partial-name warnings, and 27 short cites without their full cite in the excerpt.
- **Status:** Approved (2026-12-15)

## D11: M1 exit check wording (overrides SPEC §12, M1 row)

- **Context:** D10-P1 and P2 mean that on the free tier, a "not found" on a Westlaw cite or an Illinois neutral cite isn't proof that the case is fake. In fixture 1, Martinez and Durden (WL) come back `unverifiable` and Shaboon (`2013 IL App (1st) 111279-U`) comes back `warning`, each with a specific reason. The other 8 fake cites are `problem`.
- **Decision:** the M1 exit check reads: "Every fake cite in fixture 1 comes back not verified, with a specific reason; fixture 2 has zero problems." Tests must still use recorded responses. `tests/test_fixtures_e2e.py` asserts the exact verdict and reason for each fake cite. The P2 reporter list stays as it is.
- **M1 closed 2026-12-15:** the exit check passes, CI is green, and the clean-citation results are recorded in `eval/README.md`.
- **Status:** Approved (2026-12-15)


## D12: Non-streaming `POST /v1/checks` until M6 (overrides SPEC §6 `202` + SSE for M2–M5)

- **Context:** SPEC §6 has `POST /checks` return `202 {check_id, citation_count}`, with results over SSE. SSE is M6, but M2 needs the pane working end to end against the M1 backend.
- **Decision:**
  1. `POST /v1/checks` returns `200 CheckResponse {check_id, citation_count, citations, summary, budget_degraded}`.
     - `citations` are **exactly** the `CitationResult` objects the M6 `citation` events will send, and `summary` is the `done` payload (D6). M6 changes the transport only.
     - At M6 the endpoint moves to `202` + SSE and the pane switches with it.
  2. `GET /v1/health` is added (SPEC §6). `GET /health` stays at the root for the container health check.
  3. **CORS:** allow-list from `CORS_ORIGINS`, read after `.env` loads; the default is `https://localhost:3000`. In dev the pane calls the API through the webpack proxy on its own origin, so CORS only matters once the pane and API are on different origins (M6).
  4. **Limits:** the request cap comes from `MAX_REQUEST_CHARS` (default 200,000) and returns `413 {message}`. Duplicate paragraph ids return `422 {message}`. Per-IP limits wait until M6.
  5. **One check at a time** per server process (an `asyncio.Lock`), so the CourtListener budget and the SQLite cache stay simple. Revisit with SSE.
  6. **`matched_text` is the raw document text.** It is the paragraph's own characters, non-breaking and doubled spaces included, so Word's `paragraph.search()` can find it. Comparisons use `lookup_key`. eyecite's `all_whitespace` cleaning is mapped back to raw offsets. If the mapping fails for a cite, that cite alone falls back to the normalized text and a warning is logged (paragraph id only). The document still gets checked, and if Word's search then misses the cite, the pane shows "Couldn't find this citation in the document".
  7. **Waking-server timeout:** the pane's `/health` wait on open is configurable, because Spaces cold starts can take longer than 60 s.
- **Tests:** `tests/test_api.py` checks that `/v1/checks` equals the CLI's `--json` output on both fixtures (recorded responses only). It also covers CORS, the cap and duplicate ids. `tests/test_extract.py` covers the raw slices.
- **Status:** Approved (2026-12-15)

## D13: Opinion fetch: request path, text field, budget and cap (fills in SPEC §5 C3 "1 opinion fetch", §8)

- **Context:** Opinion fetches spend the scarcest budget we have, the `user` scope: 5/min, 50/hour, 125/day (D2). The v4 docs ([case law](https://wiki.free.law/c/courtlistener/help/api/rest/v4/case-law)) say:
  - "The `sub_opinions` field provides a list of the opinions that are linked to each cluster."
  - "In general, the best field for the text of a decision is `html_with_citations`". The other HTML/XML fields are "not usually recommended", and `plain_text` is filled in for opinions that came as PDF or Word files.
  - Clients should "use Field Selection to omit unnecessary fields".
  - The help pages show only `cluster__docket__court` and `cluster__docket__docket_number` as `/opinions/` filters. They say to list the filters with an `OPTIONS` request, which shows `cluster` too (item 1).
- **Decision:**
  1. **Path.** `OPTIONS /opinions/` (1 request, 2026-12-15) lists `cluster` as a filter (`RelatedFilter`). The docs say to discover filters this way. So one `GET /opinions/?cluster=<id>&fields=…` request returns **every opinion of the case**, with its `type` and author: **1 request per case**, whatever the number of opinions. Citation Lookup supplies the cluster ID, so finding the case costs nothing extra. If a case has more opinions than fit on one page, only the first page is used and the case is logged (count only).
  2. **Order.** All opinions of the case come in that one request. Quotes are matched against the majority types first: `010combined`, `015unamimous` (CourtListener's spelling), `020lead`, `025plurality`, then `050addendum` to `100trialcourt`. After that, concurrences (`030concurrence`, `035concurrenceinpart`) and dissents (`040dissent`). The `type` choices come from the same OPTIONS response.
  3. **Text field preference:** `html_with_citations`, `html_columbia`, `html_lawbox`, `xml_harvard`, `html_anon_2020`, `html`, `plain_text`.
     - Cleanup strips tags, star-page markers (`<span class="star-pagination">`, `<page-number>`) and footnote markers (`<footnotemark>`, `<sup>`, `<a class="footnote">`). It keeps footnote text, and maps Windows-1252 control characters (e.g. `\x97` for an em dash in Cooter & Gell's lawbox text) to the characters they stand for.
     - The cleaned text is the opinion text that evidence is verified against. Snippets are spans of it, so they are the opinion's own words, without markup.
  4. **What gets fetched.** Only cases with at least one quote attached (directly, or through a short cite, `Id.` or `supra`). Each case is fetched once per document. Opinion text is cached **forever by cluster ID** (`opinion` table, public data only).
  5. **Budget.** `Budget.acquire_request()` spends one request in each `user` window (minute, hour, day). C1/C2 run first for every cite. If fetching an opinion would go past the budget, that cite's C3 is `unknown` and its verdict `unverifiable`, with "Checking limit reached. Try again later." `budget_degraded` is set.
  6. **Per-check cap.** At most `CL_MAX_OPINION_FETCHES_PER_CHECK` requests (default 10) per check, spent on cases in document order. Cases past the cap get the same budget message. The summary line counts them: "N quotes not checked (checking limit)".
  7. **Old cache rows.** With the cluster filter, fetching opinions needs only the cluster ID, which every cached row has. `sub_opinions` is therefore **not needed**, and no refresh request is needed. (The batched refresh you approved stays unbuilt, because nothing needs it.) `slim_cluster` still drops `sub_opinions`.
  8. **Which opinion matched.** The opinion's `type` and author go into the C3 `quote` block (D16). If a quote is found **only** in a concurrence or dissent, C3 is a `warning`: "This language is from the dissent (Judge X), not the majority opinion."
- **Measured (2026-12-15).** 7 live requests in M3, all `user` scope, 0 × 429, 0 retries:

  | Request | Count | Result |
  |---|---|---|
  | `OPTIONS /opinions/` | 1 | `cluster` filter present; the `type` choices listed |
  | `GET /opinions/?cluster=` for fixture 2's quoted cases | 5 | 1 request per case. Cooter & Gell's 3 opinions (lead, concurrence in part, combined) came in one response |
  | Citation Lookup for fixture 3 | 1 | 6 cites, all 200 |

  - **Per check:** fixture 2 needs 5 opinion requests (8 quotes in 5 cases) and fixture 3 needs 4 (8 quotes in 4 cases), which is **1 request per quoted case**. With a warm cache it is 0.
  - **Size:** recorded responses are 30–334 KB per case.
  - **Text field:** `html_with_citations` was filled in for all 7 opinions.
- **Status:** Approved (2026-12-15)

## D14: When a quote passes, warns or fails (overrides SPEC §5 C3 "≥95 = pass, 80–95 = warning")

- **Context:**
  - D3 says LePhantomCite's misquotes are often one or two words swapped for synonyms. With a character-similarity pass mark of 95, a 25-word quote with one word changed scores about 97 and passes.
  - On the other side, a 3–5 word quote scores high against almost any long opinion, so a fuzzy score on a short quote proves nothing either way.
- **Decision:**
  1. **Normalize both sides:**
     - NFKC, then curly quotes and dashes become straight ones.
     - Quote marks are dropped, and whitespace runs become one space.
     - A word split by a hyphen across a line break is rejoined.
     - Footnote markers are removed.
     - Comparison is on words, ignoring case and punctuation.
  2. **Brief-side alterations:**
     - A one-letter bracket (`[T]he`, `[m]erely`) becomes that letter.
     - Longer bracketed text is a gap, like an ellipsis.
     - `[sic]` is dropped.
     - Ellipses (`...`, `. . .`, `…`) split the quote into fragments, which must match **in order**.
     - "(emphasis added)", "(citations omitted)", "(internal quotation marks omitted)", "(alteration in original)" and similar don't affect matching.
  3. **Pass:** every fragment's words appear in the opinion, in order. The evidence is the opinion span itself, string-verified by `evidence.py`.
     - These differences still **pass, with a note**: case or punctuation only (an unbracketed capital letter changed, curly vs straight quotes, internal quotation marks dropped), and a dropped footnote marker.
     - So does an omitted internal citation without an ellipsis: extra opinion words inside the span that form a citation.
  4. **Warning (near-miss):** a word changed, added or removed, with a best match of 80 or more. Shows a word-by-word diff: "Quote differs from the opinion."
  5. **Problem:** the quote has at least the minimum number of words (item 6) **and** its best match is below 80: "Quote not found in opinion."
  6. **Minimum length,** below which a fuzzy score can't decide anything: chosen by measurement (below). A quote under the minimum:
     - passes if it appears exactly (after item 1), with verified evidence;
     - otherwise C3 is `unknown` ("Quote too short to check reliably"), which doesn't change the cite's verdict. C3 counts as not having run.
  7. **Matching method:** an alignment over word tokens gives the opinion span. The span's raw text is the evidence snippet. If `evidence.py` can't verify it, C3 is `unknown` and the cite is `unverifiable` (evidence-or-nothing).
- **Eval guard (as D7):** the LePhantomCite sample reports C3 warnings and problems on **clean** quotes separately from recall.
- **Minimum length (measured 2026-12-15, offline, 0 requests):** `MIN_WORDS = 8`.
  - **Method:** random n-word phrases from one recorded opinion, matched by the C3 matcher against the opinions of a *different* recorded case. 5 cases, 120 samples per length, seed 3. Script: `eval/m3_min_quote_length.py`; data: `eval/reports/m3_min_quote_length.json`.

    | words | share of unrelated phrases scoring ≥ 80 | p50 | p95 |
    |---|---|---|---|
    | 3 | 16.7% | 68.4 | 88.9 |
    | 4 | 12.5% | 66.7 | 88.9 |
    | 5 | 5.0% | 63.3 | 80.0 |
    | 6 | 4.2% | 61.4 | 76.5 |
    | 7 | 3.3% | 59.5 | 79.2 |
    | **8** | **1.7%** | 57.9 | 70.6 |
    | 10 | 1.7% | 56.1 | 65.5 |
    | 12 | 0.8% | 53.8 | 64.2 |

  - **Choice:** at 8 words the p95 of unrelated text is 70.6, well under the 80 cut-off. Below 7 words, the p95 reaches about 80. The sample is small (5 cases); the LePhantomCite run re-checks this on real quotes.
  - **Diff op `gap`:** D16's diff list also has an op `"gap"`, which marks an ellipsis or bracketed insertion between fragments.
- **Status:** Approved (2026-12-15)

## D15: Which cite a quote belongs to (fills in SPEC §5 C3 "same or previous sentence, or parenthetical")

- **Decision:**
  1. A quote in a sentence belongs to the **first case cite after it** in the same sentence. If that sentence has none, it belongs to the first cite of the next sentence, but only when that sentence starts with a cite (a citation sentence).
  2. A quote inside a cite's explanatory parenthetical belongs to that cite.
  3. In "(quoting X)" or "(citing X)", the quote belongs to the citing case, not to X. X gets no quote.
  4. Quotes attached to a short cite, `Id.` or `supra` are checked against the opinion of the full cite it resolves to (eyecite `resolve_citations`, run on the whole document, so it works across paragraphs).
  5. **Ambiguous owner, so C3 is `unknown` and nothing is fetched:** "Couldn't tell which case this quote is from." This applies when the first cite after the quote carries a `See`/`Cf.`/`But see`/`Compare` signal (a signal means it isn't the direct source).
  6. A short cite whose full cite isn't in the document stays `unverifiable` (as in M1). Its quote isn't checked.
  7. **Filled in while building (both within SPEC §5 "same or previous sentence"):**
     - If no cite after the quote qualifies, the last cite **before** the quote in the same sentence owns it ("In Smith, 1 F.3d 1, the court held that "…"").
     - A paragraph break counts as a sentence break, so a quoted paragraph followed by a cite paragraph works.
     - A one-word quote ("cello.com", "NSI") is a term or a name, not a quotation, and isn't checked.
     - Quotes with no owner aren't checked and aren't shown.
- **Out of scope for M3 (stretch):** block quotes, meaning indented paragraphs without quotation marks. The text we receive doesn't say a paragraph is indented, so they aren't detected. Listed in the README limitations.
- **Status:** Approved (2026-12-15)

## D16: Optional `quote` block on a C3 finding (extends SPEC §6 Finding)

- **Decision:** `Finding.quote` (optional; `null` for other checks):
  - `brief_text`: the quote as written in the brief.
  - `opinion_text`: the matched opinion span, the same text as the verified evidence snippet.
  - `opinion_type`: e.g. "lead", "dissent", "concurrence", "combined".
  - `opinion_author`.
  - `notes`: pass notes (D14 item 3).
  - `diff`: a list of `{op: "equal"|"insert"|"delete"|"replace", brief, opinion}` at word level.
- `brief_text` is document text. It goes back in the response only and is never logged or stored. Changed in `models.py` and `addin/src/api/types.ts` together.
- **Status:** Approved (2026-12-15)

## D17: Record sources, two quotes in a row, Id. after "(quoting X)", and ownership strength (amends D15)

- **Context:** In the M3 live sample (`eval/README.md`), all 4 C3 `problem`s on clean quotes were Brieflint false alarms:
  - three quotes from a lower court or the record were attached to a nearby case (sample rows 335, 226, 74);
  - an `Id.` was resolved to a case cited only inside "(quoting in part Mullane …)" (row 277).
- **Decision:**
  1. **Record sources own no quote.** A quote is the record's, and C3 doesn't check it, when either of these holds:
     - Its lead-in names a lower court or the record. The lead-in is the text from the sentence start, or from the last cite before the quote in that sentence. The sources are district/trial/bankruptcy/magistrate court or judge, "the court below", "the jury", PSR / presentence report, ALJ / administrative law judge.
     - A record cite follows it directly: `App. at`, `A12`, `JA` / `J.A.`, `R.`, `ECF No.`, `Tr.`, `Dkt.`
     - An `Id.` that refers back to a record cite ("… Br. App’x 23. … “…” Id.") is the record too, whatever case eyecite resolved it to (eyecite doesn't see record cites). This affects quote ownership only; the cite's C1 result is unchanged. Found in the D17 replay (sample row 266).
     - "The Court held" and "the Supreme Court" never match. This doesn't apply to a quote inside a cite's own parenthetical.
  2. **Two quotes in a row.** If a quote ends a sentence (or a sentence break follows it), and another quote comes before the next cite, that cite doesn't own the first quote.
  3. **`Id.` ends a sentence.** "Id. Here, …" is a sentence break. Before this, only lowercase words before a period counted.
  4. **`Id.` after a reference parenthetical** refers to the last authority cited outside "(quoting X)" / "(citing X)" (Bluebook R. 4.1), not to X. This overrides eyecite only when the cite right before the `Id.` sits inside such a parenthetical.
  5. **Ownership strength.** C3 can make a cite `problem` only when ownership is **strong**:
     - the quote is in the cite's own parenthetical; or
     - the cite directly follows the quote in the same sentence or citation sentence, with no other quote in between.
     - Anything else is **weak**: a cite before the quote, a cite after another quote, or an `Id.`/short cite/`supra` whose full cite is in another paragraph. A failed match on weak ownership is at most a `warning`, with "Quote not found in opinion. It may not be from this case." (signal `quote_not_found_weak`).
- Near misses are a warning either way. Fixtures 1–3 verdicts are unchanged.
- **Status:** Approved (2026-12-15)

## D18: Brackets inside words and spelling variants (amends D14)

- **Context:** Two clean-quote warnings in the M3 live sample came from bracket handling: `produce[s]` was read as "produces", and `claim[]` as "claim". One came from a spelling variant: benefitted / benefited.
- **Decision:**
  1. A bracket attached to the middle or end of a word (`produce[s]`, `claim[]`, `th[is]`) is an alteration of that word and becomes a gap, like other bracketed text. A bracketed first letter (`[T]he`) stays a capitalization change. Punctuation-only brackets (`[,]`) and a standalone `[]` are dropped.
  2. A short, fixed list of spelling variants **passes with a note** ("Spelling differs from the opinion"). The list is in `quotes.py` and tested, and has 14 pairs: benefited/benefitted, benefiting/benefitting, traveled/travelled, traveling/travelling, canceled/cancelled, canceling/cancelling, counseled/counselled, counseling/counselling, labeled/labelled, modeled/modelled, judgment/judgement, judgments/judgements, acknowledgment/acknowledgement, focused/focussed. Any other changed word is still a word change.
- The D14 thresholds are unchanged. Bostic, Elkind and Doe (real word differences in clean-labelled quotes) still warn, and a test pins this. Warning vs problem for one-word swaps is revisited at M5 on the eval split.
- **Status:** Approved (2026-12-15)

### D2 note (M3): count requests from when the response arrives

- **Context:** The M3 live sample got 7 × 429, each asking for a 0–1 s wait (1 Citation Lookup, 6 opinions).
  - **Cause:** the limiter counted each request from when it was reserved. CourtListener counts it when it arrives, which is later, and later still for the first request of a window (connection setup). So the 6th request of a minute reached the server just under 60 s after the 1st.
  - **Ruled out:** the hourly and daily buckets (none of the 429s asked for a long wait) and `wait_until` handling (every retry succeeded).
  - **Not tested:** other traffic on the token, but nothing points to it.
- **Fix:** every attempt is counted again from when its response arrives (`Budget.settle`), which is never earlier than the server's count. A test with a simulated rolling-window server shows 2 rejections without the fix and 0 with it. Retries still count against the run cap.

## D19: C4 fetch budget and `depth` (overrides SPEC §6 "`depth=fast`: C1+C2 only")

- **Context:** C3 fetched only quoted cases. Almost every cite has a proposition, so C4 roughly doubles the opinion fetches. Measured offline in the M4 plan: fixtures need 5 / 3 / 2 extra fetches, and the M3 sample needs 55 extra fetches over 39 rows (median 1 per row). A real brief citing 30–40 cases would use nearly the whole hourly allowance (50).
- **Decision:**
  1. **Depth.** `fast` = C1–C3. `full` = C1–C4 (the default). The M1 eval scripts get an eval-only "existence and metadata only" switch, so their numbers don't change.
  2. **Shared cap.** C3 and C4 share the per-check cap `CL_MAX_OPINION_FETCHES_PER_CHECK` (10). C3's cases are fetched first, as in M3.
  3. **C4 fetch priority**, for cases not already loaded:
     1. cases already fetched for C3, or in the cache (cost nothing);
     2. cites with an explanatory parenthetical;
     3. cites with no signal, "See" or "See also", in document order;
     4. "Cf.", "See generally", "Compare".
  4. **Never fetched for C4:**
     - a cite that appears only inside "(quoting X)" or "(citing X)";
     - a "But see" / "But cf." / "Contra" cite (D21);
     - a cite whose C1/C2 already says the resolved case is a different case (`name_mismatch`): the opinion we would read is not the case the brief means, so C4 would check the wrong opinion. *(Added while building; it follows from evidence-or-nothing and only removes fetches. It takes fixture 1 from 5 extra fetches to 0.)*
  5. **Over the cap or the budget:** C4 is `unknown`, the cite `unverifiable` (SPEC §8), with "Checking limit reached. Try again later. Cases fetched this time are saved, so running the check again will check more citations." The summary counts it ("N propositions not checked (checking limit)"). It never produces a wrong verdict.
  6. **No NLI and no LLM** (the `nli` extra isn't installed and no Groq key, or privacy mode without NLI): C4 doesn't run at all, and the CLI says so, rather than marking every cite `unverifiable`. "Verified" keeps meaning every check that ran passed. *(Added while building.)*
- **Measured (offline, recorded responses):** fixture 1: 0 C4 fetches (all resolved cases are `name_mismatch`); fixture 2: 3 extra fetches (Star Mark, Simon DeBartolo, Chambers) on top of C3's 5; fixture 3: 1 extra fetch (Fishoff), and ATSI (inside "(quoting …)") is never fetched. A test pins the rerun behaviour: with the cap at 5, fixture 2's 3 propositions are over the limit; a second run on the same cache checks all of them.
- **Status:** Approved (2026-12-15)

## D20: What the claim is (fills in SPEC §5 C4 "Claim = the sentence the citation supports, plus any explanatory parenthetical")

- **Decision:**
  1. **Explanatory parenthetical:** the claim is the parenthetical, with lead-in verbs removed ("holding that", "explaining that", "noting", "finding"…). Ownership strong. "(quoting X)", "(citing X)", "(per curiam)", "(en banc)", "(emphasis added)" and similar are not explanatory.
  2. **Citation sentence after the claim** ("Claim. See X, 1 F.3d 1."): the claim is the previous sentence. Strong.
  3. **Cite ending the sentence it supports** ("Courts hold that … X, 1 F.3d 1."): the claim is the text from the sentence start up to the case name, without the signal. Strong. If that text is over 50 words, the claim is only the last clause before the cite (after the last `;`, `:` or `,`-joined clause boundary), and ownership becomes weak.
  4. **String cite** (several case cites for one claim, separated by `;`): each cite is checked on its own against the same claim. Weak (each case may support only part), so at most a warning. A cite with its own explanatory parenthetical is strong for that parenthetical.
  5. **`Id.`, short cite, `supra`:** the claim comes from its own sentence (rules 2–3), checked against the full cite's opinion. Strength follows D17: an `Id.` whose full cite is in another paragraph is weak.
  6. **Weak ownership** caps C4 at `warning`. Claim text is returned in the response only, never logged or stored.
- **Status:** Approved (2026-12-15)
- **Amended at M4 review (2026-12-16), from the item-10 sample's clean-cite warnings:**
  7. **An `Id.` that refers back to a record cite** ("… App. 6. The district court did not analyze … See id.") cites the record, not a case. It gets no claim and no C4 finding (skip `record`), using the same test as D17 item 1. Found at sample row 485, where eyecite resolved the `Id.` to BASF. Across all of aux_train, 48 `Id.`s change.
  8. **Text after the last cite of a citation sentence ends it.** If the "sentence" before a citation sentence holds cites but has more text after its last cite and parentheticals, that text is the claim. The search doesn't go further back. The text must start a new sentence: closing marks, an optional footnote number, then a capital or an opening quote. Subsequent history (", aff'd sub nom.") never counts. Found at sample row 241: no sentence break was seen after *Reed*'s parenthetical (`them. ”)`). So *Johnson v. City of Shelby* was checked against the sentence before *Reed*, a claim about First Amendment retaliation; "first amendment" had 0 hits. The cluster and the opinion text were right: the per curiam, pages 346–347. Across aux_train, 7 claims change, and fixtures 1–3 are unchanged.

## D21: Signals and C4

- **Decision** (each has a test):
  - **No signal, "e.g.", "See", "See, e.g.", "See also", "Accord":** checked normally ("plain").
  - **"Cf.", "See generally", "Compare":** at most a warning. Supports → pass; contradicts → warning; not addressed → `unknown`, with no effect on the verdict (background cites are expected not to state the claim).
  - **"But see", "But cf.", "Contra":** C4 does not run. The finding is `unknown`, "Cited as contrary authority; proposition not checked.", and doesn't affect the verdict. Not inverted: an inverted LLM label is a new way to get a false problem.
- **Status:** Approved (2026-12-15)

## D22: C4 verdicts (amends SPEC §5 verdict rules for C4)

- **Decision:** "strong" = strong ownership (D20) and a plain signal (D21).

  | Result | Verdict |
  |---|---|
  | Contradicts, LLM, verified evidence, strong | `problem` |
  | Contradicts, NLI only (incl. privacy mode), or not strong | `warning` |
  | Supports (NLI entailment ≥ 0.8, or LLM), verified evidence | pass |
  | Not addressed, LLM, strong, **and** the key-term check (below) finds 0 hits | `problem` |
  | Not addressed, otherwise | `warning` |
  | Uncertain, or evidence failed verification | `unknown` → cite `unverifiable` (SPEC §5: "evidence failed verification") |

  1. **NLI alone never makes a problem.** SPEC let NLI contradiction ≥ 0.8 fail a cite directly; legal text is where NLI is weakest, and a false problem is our worst error.
  2. **"Not addressed" → `problem` needs a deterministic confirmation.** The LLM must say `not_addressed` with strong ownership and a plain signal, **and** none of the claim's key legal terms appears anywhere in the full cleaned opinion text (every opinion of the case). The finding names the terms searched and says each had 0 hits.
     - **Key terms (fixed rule, not the LLM; tightened 2026-12-15 at review; `proposition.key_terms`, lists in `legal_terms.py`, tested in `test_proposition.py`):** a key term is a legal phrase ("attorney fee", "prevailing party", "abuse of discretion", "qualified immunity", ~170 phrases) or a distinctive single legal word ("sanction", "estoppel", "laches", ~80 words) from fixed lists, found in the claim. Both sides fold plurals and possessives ("attorneys' fees", "attorney's fee" → "attorney fee"); sentence punctuation ends a phrase; the longest phrase wins ("fiduciary duty", not also "fiduciary"). Generic words (claim, court, fail, party, fee, attorney, award, merit, …) never count alone; a test checks the single-word list holds none of them. At least 2 key terms are needed. A term "hits" if it occurs in the opinion after the same folding; `evidence.verify_absent` checks absence again, more loosely (up to 3 words between a phrase's words, plus -ed/-ing forms), so it can only keep a warning a warning.
       *Replaced at review:* the first rule took every pair of adjacent content words, which made "claim fail" and "award attorney" terms. Earlier disclosure: under that rule, modal verbs were added to its stopwords after "court must" was found once in Fishoff.
     - **Disclosure:** the lists are general legal vocabulary, written after seeing fixture 3's Fishoff claim. "merits" is deliberately not a term: it is procedural, not a doctrine. The item-10 sample is the real test.
     - **Fishoff (fixture 3):** key terms `attorney fee`, `prevailing party`, each with 0 hits.
     - Its clean-cite false-alarm rate is measured in the item-10 sample before it is final. Until then it is on, behind `C4_NOT_ADDRESSED_PROBLEM` (default on), so it can be turned off without a code change.
  3. **Fixture 3 (Fishoff).** For `problem`, either the LLM labels the claim "contradicts" and quotes a verified passage, or the not-addressed rule fires. If neither, the exit check fails, reported as such. The fixture is not tuned to pass.
  4. **Unknown and the verdict.** `unknown` from uncertainty, a failed evidence check or the checking limit makes the cite `unverifiable` (SPEC §5/§8: "verified" needs every check that ran to pass with verified evidence). D21's contrary-authority and background not-addressed `unknown`s don't affect the verdict.
- **Open question for M5:** should 1 key term with 0 hits be enough for `problem`? In the item-10 sample, four misattributed cites (102 F.2d 147, 298 F.3d 307, 324 F. Supp. 223, 91 F. Supp. 129) stayed warnings only because their claims had 1 key term, below `MIN_KEY_TERMS` = 2. Decide it on M5's split by the clean-cite false-alarm rate. Unchanged until then.
- **Status:** Approved (2026-12-15)

## D23: Passages and retrieval

- **Decision:**
  - **Passages:** the D13-cleaned text (star pages and footnote markers removed) of every opinion of the case, split on paragraphs. Paragraphs under 40 words are merged with the next; paragraphs over 200 words are split into windows of about 150 words with 30 words of overlap. Footnote text stays as its own passages. Each passage keeps its opinion's type and author.
  - **Retrieval:** bm25s with English stopwords, k = 5. A stemmer only if its package installs from a wheel.
  - **Measurement:** the right passage marked by hand for every fixture 2 and 3 proposition; recall@1/3/5 reported. k changes only if recall@5 is poor.
- **Measured (2026-12-15, offline).** 18 fixture 2/3 claims, gold passages marked by hand before the run (`eval/labels/m4_retrieval_gold.json`, an anchor string so the label doesn't depend on the split). Script `eval/m4_retrieval_recall.py`, report `eval/reports/m4_retrieval_recall.json`. bm25s 0.3.17, PyStemmer English stemmer (installed from a wheel).

  | | recall@1 | recall@3 | recall@5 |
  |---|---|---|---|
  | All 18 | 83% | 83% | 83% |

  - The 13 claims that repeat the opinion's words all hit at rank 1.
  - **Misses (3):** Fishoff in fixture 3 (expected: the opinion doesn't address the claim; the anchor is the passage that contradicts it); Star Mark (gold passage at rank 13) and Chambers (ranks 7–8), both paraphrases.
  - **Post-hoc note, not counted:** looking at the misses afterwards, Star Mark's #2 passage ("Li challenges each basis … his claims") and Chambers' #1 ("nothing in the other sanctioning mechanisms … warrants a conclusion …", the holding at 501 U.S. 46) arguably support those claims too, so the labels were probably too narrow. Not relabelled.
  - **k stays 5.** Paraphrased claims are the weak spot (n = 3 here). The item-10 sample measures it on real briefs.
- **Status:** Approved (2026-12-15)

## D24: The NLI model

- **Decision:**
  - **Candidates:** `cross-encoder/nli-deberta-v3-base`, `-small`, `-xsmall`, `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`. Licenses taken from the model cards, not assumed.
  - **Hand labels first.** About 30 claim–passage pairs (fixtures, plus clean cites from opinions cached in M3) are labelled by hand **and committed before any model is run** (`eval/labels/m4_nli_pairs.jsonl`). The set includes clean pairs where the passage only partly supports the claim.
  - **Measured:** accuracy on those pairs, CPU time per pair, peak RAM, load time; the free Space's CPU and RAM from the HF docs.
  - **Dependency:** torch CPU-only on Linux (PyTorch CPU index through uv sources; one lockfile; Windows gets the CPU wheel by default), ONNX Runtime as the fallback. The model loads once, at startup. The NLI packages are an optional extra (`nli`), so CI never installs or downloads them; CI uses a stub.
- **Measured (2026-12-15, offline after model downloads).** 36 pairs (`eval/labels/m4_nli_pairs.jsonl`, committed in 71b406f before any model ran): 24 entailment, 7 neutral (4 partial support, 2 unrelated passages), 5 contradiction (4 hand-written negations). 2 CPU threads (the free Space has 2 vCPU and 16 GB RAM, per the HF Spaces docs). Script `eval/m4_nli_compare.py`, report `eval/reports/m4_nli_compare.json`. Latency is on the dev laptop, not the Space.

  | Model (license) | 3-way acc. | Passes ≥ 0.8 | Wrong passes | Contradicts ≥ 0.8 (wrong) | Undecided | Load | Peak RSS | s/pair (p95) |
  |---|---|---|---|---|---|---|---|---|
  | `cross-encoder/nli-deberta-v3-xsmall` (Apache-2.0) | 0.56 | 8 | 0 | 8 (4) | 20 | 45 s | 0.8 GB | 0.23 (0.38) |
  | `cross-encoder/nli-deberta-v3-small` (Apache-2.0) | 0.53 | 7 | 0 | 9 (5) | 20 | 63 s | 1.2 GB | 0.28 (0.39) |
  | **`cross-encoder/nli-deberta-v3-base` (Apache-2.0)** | **0.61** | **13** | **0** | 7 (3) | 16 | 73 s | 1.2 GB | 0.54 (0.76) |
  | `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` (MIT) | not measured | | | | | | | |

  - **Choice: `cross-encoder/nli-deberta-v3-base`.** It passes the most clean pairs and, like the others, never passes a pair that isn't entailment (the 4 partial-support pairs included). Labels are read from each model's `config.json` `id2label`, because MoritzLaurer's order differs from the cross-encoders'.
  - **Contradiction is unreliable at every size** (3–5 wrong of 7–9), mostly on unrelated passages. So an NLI "contradicts" is never final when the LLM is available: it goes to the judge. "NLI only → warning" (D22) applies when there is no LLM (privacy mode, or the judge failed).
  - **MoritzLaurer not measured:** the dev machine's disk filled up during its download (246 MB free). The xsmall/small downloads were deleted after measuring. It can be run later with `--models MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`; the choice is provisional until then.
  - **Cost per cite:** 5 passages ≈ 2.7 s on 2 threads, unbatched. A 40-cite brief would spend about 2 minutes in NLI on the free Space.
- **Fixtures with the real model (`eval/m4_fixture_run.py`, CourtListener and Groq replayed, no live calls):** NLI decided 8 of the 18 C4 claims in fixtures 2 and 3 (all "supports"); the other 10 went to the LLM. Verdicts are the same as with the LLM alone.
- **MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli:** not measured (the disk was full), and dropped at review (2026-12-15): base stays.
- **Status:** Approved (2026-12-15)

## D25: The LLM judge, privacy, and the `proposition` block (fills in SPEC §5 LLM judge contract, extends SPEC §6 Finding)

- **Decision:**
  1. **Judge:** LiteLLM, Groq first, temperature 0, output schema enforced `{label, passage_id, evidence_quote, rationale}`. Input is only the claim, the citation and passages P1–P5.
  2. **Gemini fallback is off by default** (`GEMINI_FALLBACK=false`). Gemini's free tier may use prompts to improve Google's products, and claims are client text. If it is off and Groq fails (429/503/timeout/bad output), C4 is `unknown`; one failure never fails the whole check.
     - **Groq's data terms ([Your Data in GroqCloud](https://console.groq.com/docs/your-data), read 2026-12-15):** "By default, Groq does not retain customer data for inference requests." Inputs and outputs may be logged only to troubleshoot reliability errors or investigate suspected abuse, kept "for up to 30 days", in GCP buckets in the United States. Any customer can turn on Zero Data Retention in Data Controls; the page doesn't limit it to paid plans. That page doesn't say whether Groq trains on API data; the terms of use weren't checked. **Recommendation for deployment:** turn on ZDR for the Space's Groq account.
     - **Structured output ([docs](https://console.groq.com/docs/structured-outputs)):** `openai/gpt-oss-120b` and `-20b` support `json_schema` with `strict: true` ("All fields must be `required` and objects must set `additionalProperties: false`"). The judge uses `groq/openai/gpt-oss-120b` (`GROQ_MODEL` to change). Rate limits on the docs page: 10 requests/min, 100/day, 8K tokens/min, 200K tokens/day for each gpt-oss model. The page labels these as the Developer plan's limits, so the free tier may be lower.
     - **Gemini (2026-12-15):** `gemini-2.5-flash-lite` now returns 404 for accounts that didn't use it before (the docs say access to 2.5 models is limited to past users), so the default is `gemini/gemini-3.5-flash-lite`. LiteLLM 1.113.5 refuses `response_format` for that model (`UnsupportedParamsError`, raised before any request). **The Gemini fallback is therefore not verified live**; its logic is tested with a faked provider. The pricing page confirms free-tier content is "Used to improve our products: Yes" (paid: No). 4 of the 5 approved Gemini calls were counted: 2 real 404s and 2 refused locally by LiteLLM.
     - **LiteLLM:** pinned by the lockfile (1.113.5, the current PyPI release on 2026-12-15). The project's GitHub security advisories (page 1, Jun–Dec 2026) list no compromised release; older pages weren't read.
  3. **Checks on the answer** (each downgrade is counted):
     - `passage_id` must be one of the 5 passages sent. Otherwise `unknown`.
     - `evidence_quote` must appear word for word (after `evidence.normalize`) in the named passage. Otherwise `unknown`.
  4. **Privacy mode** (`options.privacy_mode`): C4 stops after NLI; anything NLI doesn't decide is `unknown`. Enforced on the server; a test checks zero LLM calls.
  5. **`proposition` block** on a C4 finding: `{claim, passage_text, rationale, label, stage, key_terms}`. `passage_text` is filled only from verified evidence; the API strips any unverified snippet before responding (test). `claim` is document text: returned only, never logged or stored. Same change in `models.py` and `types.ts`.
  6. **Plain-English stages in the pane:** "Exact text" (deterministic), "Automated comparison" (NLI), "AI review" (LLM).
- **Status:** Approved (2026-12-15)

## D26: Elided AI quotes (amends D25 item 3)

- **Context:** in M4's fixture runs, two correct cites became "Couldn't check" because the judge shortened its evidence quote with "…", which never matches the opinion as one string.
- **Decision:**
  1. The judge prompt asks for "one continuous span, with no ellipses and nothing left out" (`llm.PROMPT_VERSION` = v2).
  2. If the quote still has an ellipsis ("...", ". . .", "…"), it is split there. Pieces with no letter or digit are dropped, and sentence punctuation at a piece's ends is trimmed, so each piece is still verbatim opinion text. The quote counts only if there are 2+ pieces, every piece has at least 6 words, and all of them occur **in order in the same passage** the judge named (`llm.check_answer`, downgrade `ellipsis_short` or `evidence_unverified`). `evidence.make_evidence_ordered` checks the same against the opinion text; the snippet shows the pieces joined with " … ". A quote with only a leading or trailing ellipsis is one continuous span.
  3. OCR mismatches stay unverifiable: no fuzzy matching, and quotation marks inside a piece are not ignored.
- **Recordings:** each recorded judge answer now carries `user_key` (hash of the claim and passages only) and `prompt` (the prompt version it was recorded with). Replay matches the exact prompt first, then the same claim and passages recorded with an older prompt. 16 of the 18 fixture answers are v1; DeBartolo and Reich *supra* were re-recorded with v2. The Reich full cite was also re-recorded with v2 by mistake, in both fixtures (2 calls; a too-broad filter). Live Groq calls this session: 27 of 30.
- **Result:** Reich *supra* (fixture 3) is now verified: the v2 answer quotes the opinion's own "…" and both pieces verify in order. DeBartolo (fixture 2) stays unverifiable: the v2 answer is one continuous span, but the opinion's OCR reads "x-espect" for "respect".
- **Status:** Approved (2026-12-15)

## D27: A parenthetical must state a proposition (amends D20 item 1)

- **Context:** in the M4 item-10 sample, "(contrasting the two distinct First Amendment violations)" became the claim "the two distinct First Amendment violations". The judge rightly found nothing in the opinion that states it, which gave a warning on a clean cite. The fix asked for was a minimum claim length. Measured on all of aux_train plus the fixtures (3,664 claims), no word count separates noise from real claims:
  - "the two distinct …" (6 words) only fails at a floor of 7 words or more.
  - A floor of 7 also drops real claims: "Res judicata therefore bars Rohi's suit." (6), "partial relief is sufficient for redressability" (6), and fixture 2's "The long-shot standard governs here." (5). 244 claims (6.7%) are under 7 words.
- **Decision** (`claims.PROPOSITION_VERBS`, `claims.TOPIC_VERBS`):
  1. A parenthetical is a claim only if it states a proposition:
     - it is a quotation; or
     - its lead verb is in `PROPOSITION_VERBS` (holding, finding, stating, noting, explaining, concluding, recognizing, observing, ruling, reasoning, …), with or without "that"; or
     - its lead-in is any "-ing that".
  2. Any other lead verb (contrasting, affirming, reversing, denying, discussing, collecting, …) names a topic or a disposition. The cite has no claim, and C4 reads "Couldn't tell what statement this citation supports." `TOPIC_VERBS` lists the ones seen in aux_train and the usual ones. Unlisted verbs are treated the same way.
  3. If a proposition verb follows later in the parenthetical ("(reversing X and holding that Y)"), Y is the claim. This recovers 9 claims in aux_train.
  4. The 3-word floor for every claim is unchanged.
- **Measured effect** (aux_train, 475 parenthetical claims before):
  - **140 are dropped.** By my reading, **about 33 are bare topics or junk** (for example "the death knell doctrine", "case from Hughes, J.", "STANDARD OF REVIEW …"). **About 107 look like real claims:** dispositions that carry their reason, such as "denying certification where there was no evidence that receipts existed" or "affirming the defendant's sentence because the record showed …".
  - Fixtures 1–3: claims unchanged.
  - Item-10 sample: two clean cites change. 174 F.3d 498 goes from warning to unknown (the intended change). 667 F.3d 555, "(affirming the defendant's sentence because …)", goes from supports to unknown (a lost check).
- **Amendment (approved 2026-12-16, at M4 close): a disposition with its reason is a claim** (`claims.DISPOSITION_VERBS`, `claims.REASON_CONNECTORS`, fixed lists, tested in `test_claims.py`).
  - A parenthetical whose lead verb is a disposition verb (affirming, reversing, denying, granting, vacating, rejecting, upholding, dismissing, refusing, declining, remanding, striking, sustaining, overruling, overturning, invalidating, reinstating, modifying, setting, enforcing, awarding, excluding, ordering) is a claim when one of these connectors follows it as a whole word: "where", "because", "when", "since", "on the ground(s) that", "finding", "holding", "concluding".
  - The claim is the whole parenthetical, verb included ("denying certification where there was no evidence that receipts existed").
  - Pure topic verbs (contrasting, discussing, collecting, describing, examining, defining, …) stay no claim, with or without a connector. A disposition with no listed connector ("affirming summary judgment for the defendant") stays no claim.
  - Item 3 above comes first: "(reversing X and holding that Y)" still checks Y.
  - **Measured on the same aux_train parentheticals** (475 claims before D27). 134 of D27's 140 drops are still parenthetical drops; the other 6 are now `Id.`s of the record (D20 item 7).
    - **43 come back.** All 43 are dispositions with their reason. None is a bare topic.
    - **91 are still dropped.** Re-read with their lead verbs visible, 48 are bare topics or bare dispositions ("(collecting Fifth Circuit and Supreme Court authority)", "(affirming summary judgment in favor of the defendant-appellee)", "(reassigning case from Hughes, J.)"). **43 still look like real claims**, mostly a reason the connector list doesn't name, or a verb outside the disposition list:
      - "absent", "as", "even though", "notwithstanding", "based on", "in light of": "(denying standing … absent a showing that the subsidiary is the alter ego …)", "(invalidating 924(c)(3)(B) as unconstitutionally vague)", "(refusing to overturn indictment even though government presented forged documents)";
      - verbs not in the list, with a connector: "(permitting intervention where …)", "(distinguishing Childs because …)", "(construing the complaint liberally because …)";
      - a rule stated with "requiring …" or "rejecting …": "(requiring movant to show actual disclosure …)", "(rejecting the death knell doctrine)".
    - My earlier split (about 107 real, about 33 junk) was read from text with the verb already removed. With the verbs visible, I count bare dispositions such as "affirming summary judgment" as no claim, which moves about 15 into the junk group. **No junk parenthetical passes under the amendment.**
    - Fixtures 1–3: claims unchanged. Item-10 sample: 667 F.3d 555 is checked again (NLI: supports, evidence verified).
  - Widening the lists (more connectors, `permitting`/`allowing`/`distinguishing`) waits for M5, measured on the split, not tuned on aux_train.
- **Status:** Approved (2026-12-16), amendment included.

## D28: Docket numbers in a case name; a sentence that starts with a signal and a case name is a citation sentence (amends D20 items 2–3)

- **Context:** M4 item-10 sample row 736 (misattributed), "… cannot be used to impeach his testimony at trial. See United States v. Jerome Susskind (91-1003) James Rumler (91-1004) and Scott Nickerson (91-1005) 4 F.3d 1400 (1993)."
  - The docket numbers stop eyecite's case name at "(91-1003)", so the text before the name ("See United States v. Jerome Susskind (91-1003)") became the claim.
  - The judge then said "supports" because the opinion cites *United States v. Susskind*. That counts as a miss, but it comes from Brieflint's claim extraction, not from the dataset or the judge.
- **Decision** (`claims._NAME_TOKEN`, `claims._DOCKET`, `claims._SIGNAL_LED_NAME`, tested in `test_claims.py`):
  1. **A docket number is part of a case name** when the words before a cite are trimmed back to the name: "(91-1003)" in parentheses, and "No." / "Nos." followed by "91-1003". A bare number range ("374-75", a pin cite) is not a name word.
  2. **A signal and then a case name is a citation sentence.** If the text before a cite, after trimming, starts with a signal and contains " v. ", it is the signal plus a case name eyecite cut short: there is no claim in it. The signal is the one at the start ("Cf. O’Bryan v. Holy See" is weak, not "See"), and the claim is the previous sentence (D20 item 2). The same test applies when D20 looks back past earlier citation sentences.
- **Measured** (all aux_train and the fixtures): **11 claims change.** In all 11 the old claim was a cut-off case name.
  - 10 are now the sentence the cite supports. One example: 4 F.3d 1400 now checks "The Supreme Court held that a defendant's silence after being read his Miranda rights cannot be used to impeach his testimony at trial."
  - 1 is now a heading: aux_train line 875, "The primary legal holding".
  - Fixtures 1–3: claims unchanged.
  - Item-10 sample: only row 736 changes. Re-judged: not addressed ("None of the provided passages discuss Miranda warnings, a defendant's silence, or the use of that silence for impeachment"), so it becomes a **warning**: the misattribution is caught.
- **Status:** Approved (2026-12-16)

## D29: M5 evaluation protocol: tune on aux_train, freeze, run the held-out subset once (amends D3 "Evaluation protocol")

- **Context:** M3, M4, D22 and D27 left three threshold calls for M5. Tuning and reporting on the same rows would overstate every number.
- **Decision:**
  1. **Splits.** Tuning: `aux_train`. Reporting: `eval` (the paper's 390-row test split). The tuning set is the 140 `aux_train` rows that are fully cached (all lookups and opinions from the M1, M3 and M4 samples; 0 CourtListener requests). They were picked for checkability, so tuning numbers are for choosing thresholds only and are never reported as results. The row list is `eval/reports/m5_tuning_rows.json`.
  2. **The three calls**, each measured on the tuning set only:
     - (a) a one-word swap in a quote: `warning` or `problem`;
     - (b) 1 key term with 0 hits: enough for `problem` or not (D22 `MIN_KEY_TERMS`);
     - (c) wider D27 connector and verb lists.
  3. **Decision rule (pre-registered).** A change is adopted only if, on the tuning set, it adds at least 2 problem-level catches (a, b) or at least 2 catches (c), adds **0** clean-cite problems, **and** adds at most 1 clean-cite warning. Each result is shown with its clean-cite denominators before anything changes. If several variants of one call pass, the one with the most added catches is taken; ties go to the narrower variant. Anything outside the rule goes to the user.
  4. **Freeze.** One commit plus D33 records the rules, the numbers behind them, and the label-error exclusion rule (D32 item 4). `eval/reports/m5_frozen.json` pins:
     - the git tree hash of `backend/src/brieflint`;
     - the Groq model ID, the temperature and the prompt hash (SHA-256 of `llm.SYSTEM` and `llm.PROMPT_VERSION`).
     Every held-out record carries these values. The harness refuses to start or resume if any of them differs from the frozen values, or if the rule code has uncommitted changes. If Groq retires or refuses the model mid-run, the run stops and reports it; it does not switch models.
  5. **Held-out once.** No rule changes after seeing held-out results. If something must change, the changed run goes to a separate report and the README shows both numbers.
- **Status:** Approved (2026-12-16)

## D30: Held-out subset, budget and resumable runs (replaces SPEC §9 "e.g., 200 excerpts")

- **Subset.** Each eval row is assigned to the rarest hallucination category it contains (order: non-existent, name mismatch, misquote, wrong pincite, content misrepresentation), or to "clean". Rows are drawn at random within each group, seed 20261216: all 29 non-existent, all 32 name-mismatch, all 28 misquote, 12 of 19 wrong-pincite, 30 of 105 content-misrepresentation and 25 of 177 clean rows, **156 rows** in all. They cover every labelled non-existent (32), name-mismatch (63) and misquote (42) cite in the split, 46 of 53 pincite and 52 of 131 misrepresentation cites, plus 461 clean cites. The row list is `eval/reports/m5_heldout_rows.json`.
- **Budget estimate** (offline, from the M4 preflight's `plan_run`, calibrated on M4 actuals): CourtListener ~306 requests (upper bound 379); Groq ~305 calls (upper bound 462).
- **Daily caps:** CourtListener 110 of 125 (the rest is headroom for retries and manual checks); Groq 90, and the run stops calling Groq once its `x-ratelimit-remaining-requests` header falls under what the row in progress may need.
- **Day-1 download before the freeze:** lookups and opinions for the held-out rows go into the cache. Nothing is checked, and the script prints request counts only: no verdicts, no coverage, no stats joined to labels.
- **Harness rules:**
  1. A preflight runs on every invocation: the cache plan, the API Usage check and the Groq stop rule (as in the M4 runner).
  2. Rows run in one seeded random order. Lookups are batched first (an existence-only pass over the day's pending rows), then each row runs on its own and is timed.
  3. **A row is written only when it finished cleanly.** If any of its cites hits the run cap, the budget or a Groq failure (429, 503, timeout, quota stop), the row is discarded, its downloads stay cached, and the run stops for the day. "Checking limit reached" never becomes a recorded verdict. A row discarded twice for a transient, non-budget failure is then kept as the product would show it (C4 `unknown`), and is reported as such.
  4. **The next invocation always restarts at the first unfinished row in the seeded order.** So the finished rows are always a prefix of one random permutation: a discarded row is retried before any later row, and no row is ever skipped. A partial run is a random subset, not one biased towards cheap rows. Discards are counted and reported.
  5. The excerpt-level fetch cap (`CL_MAX_OPINION_FETCHES_PER_CHECK`) is lifted for the eval. The report counts rows that would have hit the product's cap of 10.
- **Status:** Approved (2026-12-16)

## D31: Ablation levels computed from one run (fills in SPEC §9 "Ablations")

- **Decision:** the held-out run records each citation's outcomes per check (signal, status, stage, evidence-verified flag; no document text). The levels are computed offline from it, with no requests and no LLM calls:
  1. **Existence:** CourtListener's lookup status plus D7's local reporter checks. A lookup with several clusters is `ambiguous` (a warning), with no D9 name matching. This is roughly "CourtListener alone".
  2. **+ Metadata:** the recorded C1 and C2 outcomes (D9 included), through `verdict.decide`.
  3. **+ Quotes:** C1–C3 outcomes, through `verdict.decide`.
  4. **+ NLI:** a replay from the cache in privacy mode (the shipped NLI-only behaviour).
  5. **+ LLM judge:** the full run.
- The judge is never re-run for an ablation. `verdict.decide` stays the only code that turns findings into a verdict.
- **Status:** Approved (2026-12-16)

## D32: M5 metrics (fills in SPEC §9 "Metrics")

1. **Unit.** The citation, as eyecite extracts it. A labelled cite that eyecite doesn't extract is "not extracted". The paper's unit is the hallucinated *segment* (§4.1; a prediction matches if one string contains the other), so per-citation numbers are not the same measurement. Every table that sets them side by side says so in its header.
2. **Checked or not.** A cite is checked if its verdict is `verified`, `problem` or `warning`, unless its only warning is C1 `ambiguous`, which counts as unchecked ("ambiguous"). `unverifiable` cites are unchecked, with the reason taken from their signals: full cite cut from the excerpt, WL/LEXIS, unknown reporter, no opinion text, evidence not verifiable, uncertain, lookup error, budget. Ambiguous-cite warnings are still counted and listed, so they aren't hidden.
3. **Recall per category** = caught ÷ checked, where caught means `problem` or `warning`, with a Wilson 95% interval. Coverage (checked ÷ labelled) and the unchecked reasons are shown next to it. **End-to-end recall** (caught ÷ labelled, unchecked counted as not detected) is a separate column; it is the one to read against the paper, with item 1's caveat. Each category also shows: caught by its intended check (D3 mapping), caught by another check, missed although the intended check ran, and intended check not run. Wrong pincite is marked out of scope (C5 isn't built).
4. **Clean-cite false-positive rate**, problems and warnings as separate rates, with Wilson intervals; the denominator is checked clean cites. **The headline excludes only spans the dataset marks `optional`.** Suspected label errors are listed one by one next to it, and a second rate "excluding suspected label errors" is shown, marked as secondary. What counts as a suspected label error is frozen in D33 before the held-out run.
5. **Excerpt-level accuracy:** an excerpt counts as flagged if any of its cites is `problem` or `warning`. It is reported raw on the subset and re-weighted to the eval split's group sizes.
6. **Cascade share:** C4 decisions by stage (deterministic, NLI, LLM), and the stage of the finding that set each verdict.
7. **Evidence-check downgrades** by type, per judge call.
8. **Latency:** per excerpt and per citation (excerpt time ÷ its citations), p50 and p95. It excludes time waiting on the CourtListener limiter, the spacing between Groq calls, and the batched lookup pass. Measured on the dev laptop, not the Space.
9. **CourtListener requests and LLM tokens per 100 citations:** the day-1 download plus the run, from a nearly cold cache (18 of 885 lookup keys and 5 opinions were cached beforehand).
10. **Intervals:** Wilson 95% for every rate.
- **Status:** Approved (2026-12-16)

## D34: Non-case sources and citing-source names (extraction fixes, amends D7 and D10-P3)

- **Context:** on the M5 tuning split (aux_train, D29), two Brieflint errors made clean citations `problem`s:
  - `141 Cong. Rec. 14570 (1995)` was flagged by D7 as "No such reporter": the Congressional Record is not a case reporter.
  - "The single Fifth Circuit case cited by Schlumberger, Doe v. A Corp., 709 F.2d 1043" gave eyecite the plaintiff "Schlumberger, Doe", so C2 called the real case (*John Doe v. A Corporation*) a different case. That one error made 3 cites problems: the full cite, a short cite and an `Id.`.
- **Decision:**
  1. D7's shape pass skips legislative, executive and rule sources as non-case cites: `Cong.` (Cong. Rec.), `H.R.`, `S. Rep.`, `Rep. No.`, `Doc.`, Attorney General and Comptroller General opinions, `Exec. Order` and the Federal Rules, in addition to the statute and regulation tokens it already skipped. These are dropped like other statutes in the shape pass, never flagged. The list only applies to abbreviations that aren't case reporters in reporters-db.
  2. When a reference phrase ("cited by", "cited in", "quoted in", "quoted by", "relied on/upon by", "discussed in", "followed by", "adopted by", "applied in", "approved in") comes right before a case name and eyecite's plaintiff has a comma, the part up to that first comma names the citing source and is dropped from the case name. The name, `full_text` and the name start move with it, so the words become part of the sentence the claim is taken from. A comma name with no such phrase ("Smith, Jones v. Brown") is unchanged.
- **Tests:** `test_extract.py` (4 non-case sources, 3 reference phrases, 1 unchanged comma name).
- **Measured:** fixtures 1–3 verdicts unchanged (`m4_fixture_run.py`); the tuning-split effect is in `eval/reports/m5_tuning.json`.
- **Status:** Approved (2026-12-16)

## D35: A citation's verdict is its worst real finding (amends SPEC §5 verdict rules, extends SPEC §6)

- **Context:** `verdict.decide` ranked `unverifiable` above `warning`. A quote near-miss (a warning) on a cite whose proposition couldn't be decided showed as "Couldn't check", and the near-miss was hidden. On the tuning split, adding C4 *lowered* misquote catches from 6 to 5 for that reason.
- **Decision:**
  1. Order: `problem` > `warning` > `unverifiable` > `verified`. A cite is `unverifiable` only if no check produced a finding. `verified` is unchanged: every check that ran passed with verified evidence.
  2. `CitationResult.notes` (new, a list of strings; `models.py` and `types.ts` together) lists each check that couldn't run on a `problem` or `warning` cite: "Proposition couldn't be checked: …", "A quote couldn't be checked: …", "Citation couldn't be looked up: …". `verdict.notes` builds them next to `decide`.
  3. The CLI prints each note under the cite ("Note: …"), and the pane shows them under the reason. Tests: `test_checks.py`, `test_cli.py`, `ResultsList.test.tsx`.
- **Status:** Approved (2026-12-16)

## D33: Rules frozen for the held-out run (D29 item 4)

- **Threshold calls,** decided on the tuning split by the D29 rule. Source: `eval/reports/m5_tuning.json`. Clean denominators: 455 clean cites, 82 checked.

  | Call | Variant | Problem catches added | Clean problems added | Clean warnings added | Result |
  |---|---|---|---|---|---|
  | (a) quote near-miss becomes a problem | one word swapped / only swaps / any change | 1 / 3 / 4 | 2 / 3 / 5 | 0 / 0 / 0 | **Unchanged** (warning) |
  | (b) one key term with 0 hits is enough (D22) | `MIN_KEY_TERMS` 2 → 1 | **4** (298 F.3d 307, 102 F.2d 147, 91 F. Supp. 129, 324 F. Supp. 223) | **0** | **0** | **Adopted** |
  | (c) wider D27 lists | more connectors / more disposition verbs / rule verbs | 0 (0, 0 and 2 claims gained, all clean) | — | — | **Unchanged** |

  - (a): the clean problems it would add are real slips in the source briefs, labelled clean (e.g. *Apple*).
  - (b): the 4 Groq calls (approved) all returned "not addressed". All 20 clean claims with one key term (strong ownership, plain signal) find their term in the opinion, so none could flip.
  - The tuning replay had no stored judge answer for 56 claims. Their C4 fell back to NLI-only behaviour. That doesn't change (a) (C3 only), (b) (all 4 candidates were judged live; the clean side needs no judge) or (c) (no claims gained on flagged cites).
- **Also frozen:** D34 (extraction fixes) and D35 (verdict order and notes). On the tuning split, clean-cite problems went from 6 to 2, both real errors in the source briefs (*DeShaney* and *Memco*). Misquote catches: 6 with C1–C3 and 7 with the full pipeline (it was 5 before D35). Fixtures 1–3: verdicts unchanged.
- **Pins** (`eval/reports/m5_frozen.json`, written by the freeze commit): the git tree hash of `backend/src/brieflint` at that commit; judge `groq/openai/gpt-oss-120b`, temperature 0, prompt hash `fc4da67c3347f980` (`llm.PROMPT_VERSION` v2). The harness refuses to run or resume on any difference (D29 item 4).
- **Suspected label errors (frozen rule).** The headline FPR excludes only `optional` spans. A flagged clean cite is listed as a suspected label error, and left out of the **secondary** rate only, when its entry records evidence of one of these:
  1. **Wrong case at the cite:** CourtListener has a differently named case at the cited volume and page, and the named case is at another location. Shown by a Citation Lookup (from the cache, or one recorded request). Examples: Beros (833 F.2d 445 vs 455), *DeShaney* (89 vs 489 U.S. 189).
  2. **The brief's own quotation differs from the opinion:** C3 flagged the quote, the matched opinion span is the passage the brief quotes (the same sentence, shown in full), and the cached text at that span has no OCR or markup errors (checked and noted). Examples: *Apple*, *Memco*, *Bostic*, *Elkind*, *Doe v. A Corp.*
  3. **The dataset's own correction log** (`updates/source_brief_errors.jsonl`) lists the cite.
  - **Never listed:** a C4 flag, because whether an opinion supports a proposition is the judge's reading, not a checkable fact. So a cite like *Tazewell* (M4) stays in both rates. Also never listed: a flag caused by a Brieflint extraction or ownership error.
  - Each entry gives the row, the cite, the finding and the evidence. Entries are added after the run under this rule only. `report.py` prints them next to the rates.
- **Held-out run:** once, under these pins, by D30's procedure. The day plan is in the M5 notes, from the quotas measured on 2026-12-16 (Groq free tier: 100 requests/day and 8,000 tokens/minute from the response headers; CourtListener `user`: 125/day).
- **Conditions of approval (2026-12-16):**
  1. Every held-out record also pins the NLI model and its revision (the locally cached `main` snapshot, loaded with `HF_HUB_OFFLINE=1`, so the Hub is never asked for a newer one), the `uv.lock` hash, and the eyecite and reporters-db versions. The harness refuses to run or resume on any mismatch.
  2. The freeze commit is pushed, and the held-out run starts only once CI is green on it.
  3. Quota left over on the freeze day may be used only in seeded order, with `--max-requests 0`: the run stops at the first row that needs a CourtListener request, and never skips ahead to a later row that is cached.
- **Freeze commit:** `ebe87e3` (pushed 2026-12-16; CI green on that commit: backend and add-in jobs passed). The held-out run uses the rule code and pins stored in `eval/reports/m5_frozen.json` at this commit.
- **Status:** Approved (2026-12-16), with the conditions above.

## D36: Drip mode for the held-out run (departs from D30 harness rules 2 and 3)

- **Context.** D30 planned a download before the freeze and daily batches gated by a 110-request preflight. The download never ran: CourtListener's day limit is a rolling 24-hour window, only 22 requests were free, and the preflight refused it (0 requests sent). Under a rolling window, all-or-nothing batches leave most of each day's quota unused. On 2026-12-16 the drip mode (`run_benchmark.py drip`) was approved: rows run in seeded order, each when the quota covers its worst-case need (day remaining minus 10, and the hour remaining), and each row is judged in the same process, so the cache has one writer.
- **Departure 1: no batched lookup pass (D30 item 2).** Why: the drip decides row by row, and a batched pass needs the whole day's quota at once. Effect: lookups go out per row, which can take more requests than batching. Latency for rows with uncached cites includes their lookup request, which D32 item 8 meant to leave out, so those latency figures are slightly pessimistic (the report says so). Verdicts are unaffected: a lookup returns the same answer batched or not.
- **Departure 2: two more discard reasons (D30 item 3).** A dropped cache connection (`cache_error`) or a CourtListener connection failure (`cl_error`) discards the row in progress. Why: on 2026-12-17 a dropped Turso connection crashed the run partway through a row; and a CourtListener connection failure would otherwise have been saved as a normal row ("lookup error"), which item 3 ("written only when it finished cleanly") doesn't allow. Effect: 1 `cache_error` discard (row 47), 0 `cl_error`; none of the 156 saved rows contains a CourtListener failure signal.
- **Departure 3: retry counting (D30 item 3).** Quota waits and cache drops don't count towards "kept after two transient failures": the row is retried until it finishes, and the run stops if the same row drops the cache 5 times. Why: they say nothing about the row itself. Effect: no row reached a third transient failure (`kept_after_transient_failures: 0`).
- **Why the results aren't biased.**
  - 16 discards on 2 rows: row 47 once (`cache_error`) and row 57 fifteen times (`budget`). All 15 came from the limiter bug below and were refused before any request was sent.
  - Each discarded row was retried before any later row, so the 156 saved rows are exactly the seeded order (checked). No row was skipped or kept after failures.
  - Discarded attempts left their downloads in the cache and their judge answers in the answer store, and the retry reused them: the same data CourtListener returns, and the same pinned model at temperature 0 with the same prompt hash. Reuse is how every run works (D13).
  - Pins were checked on every start; all 156 rows carry identical pins.
- **Backend limiter bug.** `Budget.sync_from_usage` (through `SlidingWindow.set_remaining`) only adds: the server's usage is recorded as one lump stamped "now" and stays for the whole window after the server's rolling count drops. In a process running for hours the local day window fills up and refuses requests the server would allow: from 21:31 UTC on 2026-12-17, row 57 was refused 15 times while the server showed 44 requests free. Eval-only workaround (`resync` in `run_benchmark.py`, commit `6ac13c0`): clear the windows, then sync, before each row. The backend limiter is pinned rule code and stayed unchanged until after the report; the fix is D37.
- **Status:** Accepted (2026-12-20)

## D37: The limiter follows CourtListener's rolling count down as well as up (post-freeze fix)

- **Context.** D36: `SlidingWindow.set_remaining` only added usage, so a process running for hours refused requests CourtListener allowed (known post-freeze bug B9). The fix was held back until the M5 report was out.
- **Decision.** A sync makes the local window match the server's count: extra server usage is recorded as of now; when the server counts less (its rolling window let old requests go), the oldest local events go first. The server's count is authoritative. Regression tests cover both directions and a server that runs for 30 hours after starting with earlier processes' usage still in the day count (all three fail on the old code).
- **No verdict changes.** The limiter decides only when requests are sent, never what a check concludes. Checked with `run_benchmark.py verify`: an offline replay of all 156 held-out rows from the cache and stored judge answers, full and privacy mode, gives records identical to `eval/reports/` and an identical results table (the replay makes no live calls: 2 lookups the run never cached, because CourtListener could not parse them, are answered "unparsed" as they were live; 0 judge answers missing, 0 opinion fetches); `report.py --check` passes. The eval-only `resync` workaround (D36) stays for runs of older code.
- **Status:** Accepted (2026-12-20)

## D38: SSE transport (replaces D12's synchronous POST; fills in SPEC §6)

- **Context:** SPEC §6 has `POST /checks` → `202` and results over SSE. D12 kept a synchronous `200` until M6. The pipeline runs in stages (C1/C2 for every cite, then C3, then C4), and a cite's verdict needs all of its findings.
- **Decision:**
  1. `POST /v1/checks` returns `202 {check_id, citation_count}` and starts the check at once. **The synchronous POST is removed.** Tests compare the stream with `run_check` and the CLI's `--json`.
  2. `GET /v1/checks/{id}/events` sends `citation`, `progress`, `budget`, `done`, `error` (SPEC §6, D6).
     - A `citation` event goes out once nothing is left to run for that cite, so many cites still arrive together at the end of C4.
     - `progress` gets an optional `stage`: `queued | looking_up | quotes | propositions`, so the pane can say "Waiting for another check to finish…".
     - A ping every 15 s keeps proxies from closing the connection.
  3. **Events live in memory only**, so the pane can reconnect with `Last-Event-ID`. They are deleted once `done` has been delivered, or 2 minutes after the check ends, whichever comes first. Paragraph text is dropped when the check finishes.
  4. **Queue:** one check runs at a time (D12 item 5), with at most 3 waiting. Past that: `503 {message: "Brieflint is busy. Try again in a minute."}`.
  5. The pipeline takes an optional event callback. Without it, behaviour is unchanged.
  6. `GET /v1/budget` (SPEC §6) is added, so the pane can show the budget banner on open.
- **Filled in while building (slice 2):**
  - "Delivered" can't be confirmed on a socket: a stream whose client has already gone also "sends". A job is therefore deleted `BRIEFLINT_DELIVERED_GRACE_SECONDS` (10) after its last event is sent, so a client that reconnects with `Last-Event-ID` still gets `done`. A test covers this race; it was found by the reconnect test.
  - A job with no listener for `BRIEFLINT_ORPHAN_GRACE_SECONDS` (30), whether the client never connected or dropped and didn't come back, is cancelled. It ends with an `error` event ("The check was stopped because no one was waiting for it."), and the lock is released. This keeps a closed pane from spending the shared budgets.
  - The other limits are set in env: `BRIEFLINT_MAX_WAITING_CHECKS` (3) and `BRIEFLINT_EVENTS_KEEP_SECONDS` (120).
  - Citation extraction runs once, in the POST (off the event loop), to give `citation_count`. The pipeline reuses it.
  - An exception during the check, or in the stream after the response started, ends the stream with one `error` event, "Something went wrong while checking. Try again.". The log records the exception type and stack frames only (slice 1).
  - `CheckResponse` is removed from `models.py`. In `types.ts` it stays as a client-side type for what the pane assembles from the stream.
- **Frozen rules (post-freeze change, like D37):** the callback changes `pipeline.py`, so the git tree hash of `backend/src/brieflint` no longer matches `eval/reports/m5_frozen.json`. The guard is the offline held-out replay (`run_benchmark.py verify`, full and privacy, then compare), which must give **0 diffs**, plus `report.py --check`. The held-out results and README tables are unchanged. Slice 1 also changed `llm.py` (LiteLLM logging only) and `api.py`; the replay covers them too.
  - **Replay at slice 2 (commit `283469c`, rules tree `7bdc263b399a`; frozen `424d51f686ea`), 2026-12-20:** `run_benchmark.py verify`, offline. Full: 156 rows, 0 judge answers missing, 0 opinion fetches, 2 uncached lookups answered "unparsed" (as in D37). Privacy: 905 records. Compare: **0 full-run differences, 0 privacy differences; results table identical**. `report.py --check` passes. The two parts must run one after the other: run at the same time, they both open the local Turso replica and the second fails with "database is locked".
  - **Replay after slices 3–4 (commit `d33bbc8`, rules tree `4f1e11f0ee0c`), 2026-12-20:** same command, run full → privacy → compare one after the other. Full: 156 rows, 0 judge answers missing, 0 opinion fetches, 2 "unparsed" lookups. Privacy: 905 records. Compare: **0 full-run differences, 0 privacy differences; results table identical**. `report.py --check` passes. This covers the public budget, the Groq gate (`llm.py`) and the privacy guard. Slices 6, 8 and 9 (part 1) don't touch `backend/src/brieflint`, so the tree is the same at `bc9fd57`. (An earlier run at `12d9c8a` is void: its privacy part refused to start because of uncommitted changes.)
  - The replay is run again before deploy if a later slice changes `pipeline.py` or `llm.py`, and the final commit is recorded here.
- **Status:** Open (approved for build 2026-12-20)

## D39: Public budget and the owner's reserve (fills in SPEC §6 abuse protection and §8)

- **Decision:**
  1. **Per IP:** `PER_IP_CHECKS_PER_HOUR` (10), counted when a check is accepted. Over the limit: `429` with `Retry-After` and a plain-English message.
     - IPs are kept only in memory, as salted hashes. **The salt is random, rotates daily and is never written anywhere.** IPs are never logged.
     - The client IP comes from the forwarded header HF Spaces sets (checked in the docs before building).
  2. **CourtListener daily cap:** public checks stop spending when CourtListener's own `user` day count is at or below `CL_OWNER_RESERVE` (25 of 125), read from the API Usage endpoint (D37 sync).
     - The reserve is headroom on the shared token, with no owner key. The owner's local runs with the same token count against the same day total.
     - A check starts only if its lookup request fits. Otherwise: `503` "Today's checking limit has been reached. Try again tomorrow."
     - Once a check has started, C1/C2 always finish. Opinion fetches past the cap leave C3/C4 `unverifiable`, "Checking limit reached. Try again later.", and a `budget` event is sent.
  3. **Groq daily cap:** `GROQ_PUBLIC_DAILY_CAP` (80; the free tier gave 100/day in D33).
     - Calls are counted per UTC day in the **production** database (counts only, no text). Groq's `x-ratelimit-remaining-requests` header can only lower what is left.
     - **A short Groq 429** (per minute or tokens per minute): if `Retry-After` is ≤ 20 s, the server waits, once per claim. The wait counts towards the check's time. If the wait would be longer, that claim falls back to NLI only, with the note below.
     - **A daily-limit 429, or reaching the cap,** marks Groq "out" for the rest of the check.
     - **When Groq is out,** C4 runs NLI only, the same path as privacy mode. NLI alone never gives a problem (D22). Undecided claims get "AI review isn't available right now (daily limit). Checked by automated comparison only."
     - The `budget` event and `GET /v1/budget` add `ai_review_available: bool`. The pane shows a banner.
- **Tests:** one for each path: per-IP 429, refused at start, CourtListener cap mid-check, short Groq 429 (wait, and too long to wait), daily Groq 429, Groq cap reached.
- **Amended at slice 3 approval (2026-12-20):**
  - The client-IP header is configurable (`BRIEFLINT_CLIENT_IP_HEADER`, default `x-forwarded-for`, rightmost entry; `-` means the socket peer, for local development). A missing or unparsable value goes to one shared "unknown" bucket that has the same limit: the server never fails open. `/v1/budget` shows how many checks went into that bucket today.
  - An SSE heartbeat (a comment line every `BRIEFLINT_SSE_PING_SECONDS`, 15) keeps proxies from closing a quiet stream during C4. Tests show heartbeats change neither the result nor `Last-Event-ID` resume.
  - `/v1/budget` shows only what a visitor needs: `checking_available`, `ai_review_available`, `checks_left_this_hour` (for the caller) and `checks_without_client_ip_today`, plus `degraded`. It doesn't show the reserve size or any provider counter. **This departs from SPEC §6** ("Budget shows remaining CourtListener allowance"). The `budget` SSE event likewise carries `{degraded, checking_available, ai_review_available}` instead of `courtlistener_remaining`.
- **Filled in while building (slice 3):**
  - **Telling Groq 429s apart, by headers only.** Groq's docs (rate-limits page, read 2026-12-20) define `retry-after` ("In seconds", sent only on a 429) and say `x-ratelimit-remaining-requests` "Always refers to Requests Per Day". They don't show 429 bodies, so the body is never read. A 429 is:
    - **daily** if `x-ratelimit-remaining-requests` is 0, or if `retry-after` is 60 s or more (no per-minute window needs a longer wait);
    - **short** if `retry-after` is ≤ `GROQ_SHORT_WAIT_MAX_SECONDS` (20); the server waits once per claim, and a second short 429 on the same claim counts as busy;
    - **busy** otherwise (20–60 s, or no `retry-after`): that claim falls back to NLI with "AI review was busy. Checked by automated comparison only.", and the next claim tries Groq again.
    - A successful answer with `x-ratelimit-remaining-requests` = 0 also turns Groq off.
    - **Not verified against a live Groq 429** (that would spend quota). The tests build LiteLLM's own `RateLimitError` with these headers.
  - **When Groq is off,** the claim follows exactly the privacy-mode (NLI only) path, and the note is appended to the finding's summary. The signal, and so the verdict, is unchanged. A test checks that the verdicts equal a privacy-mode run, both when the daily limit is hit and when the cap was reached before the check.
  - **Groq counts:** every call that reached Groq counts, except a 429. The counts are stored per UTC day in the database's `daily_counter` table (counts only). "Exhausted" also lives in memory until `retry-after` runs out or the UTC day ends.
  - **CourtListener reserve:** the limiter refuses a request that would leave fewer than `CL_OWNER_RESERVE` requests in its day window. The opinion-fetch path then gives "Checking limit reached". The day window is kept in step with CourtListener's own count through the API Usage endpoint (its own throttle), at most once every `CL_USAGE_SYNC_SECONDS` (60; 0 = off). If a sync fails, the local count is kept and the failure is logged by type. With no reserve (the CLI and eval), the limiter behaves as before.
  - **No per-day check count (decided 2026-12-20).** `/v1/budget` keeps `checking_available` plus the per-hour count; there is no `PUBLIC_CHECKS_PER_DAY`. **Why:** the scarce resource is CourtListener requests, and a check uses anywhere from 0 requests (all cached) to 11 (1 lookup plus 10 opinion fetches). Turning the request allowance into "checks left today" would be a guess, and a separate daily check cap would add a second limit that doesn't track the real cost.
  - **Total short-429 waiting per check (amended 2026-12-20):** at most `GROQ_MAX_WAIT_PER_CHECK_SECONDS` (60). A short wait is taken only if it fits in what's left. After that, a short 429 sends its claim to NLI with the "busy" note, Groq stays on, and the next claim still asks it. Test: `test_short_waits_stop_at_the_per_check_cap`.
- **Status:** Open (approved for build 2026-12-20)

## D40: Footnotes go after their body paragraph (fills in SPEC §7.3)

- **Decision:**
  - With WordApi 1.5, footnote paragraphs are sent with `location: "footnote"`, right after the body paragraph that holds their reference mark. Otherwise an `Id.` or *supra* in a footnote would resolve against the wrong cite.
  - Without 1.5, the summary says "Footnotes not checked (this version of Word can't read them)". Footnotes are never skipped silently.
  - A footnote cite that can't be anchored shows "Couldn't find this citation in the document". It is never dropped.
- **Built (slice 6):**
  - Reading uses `Paragraph.footnotes` and `NoteItem.body.paragraphs` (WordApi 1.5), in three syncs. A footnote paragraph's id is `fn<body index>.<note>.<paragraph>`, so a result maps back to it without keeping Word proxies.
  - If reading footnotes throws, the body is still checked and the pane says "Footnotes not checked (Word couldn't read them this time)".
  - Without WordApi 1.5 the pane shows the D40 notice after every check, since it can't tell whether the document has footnotes.
  - Clear, select and "earlier markers" also look in each footnote body's content controls.
  - **Not documented, so checked by hand (MANUAL_CHECK):** whether `insertContentControl` and `search` work inside a footnote body; whether `body.contentControls` also lists controls in footnotes (handled either way: controls are deduplicated by tag); whether a body paragraph's `text` includes the footnote reference mark.
- **Status:** Open (approved for build 2026-12-20)

## D41: Brieflint Word comments are found by their prefix

- **Decision:**
  - Comments can't carry tags, so a Brieflint comment is any comment whose text starts with "Brieflint:".
  - **Add as comments** (WordApi 1.4; the button is hidden without it) adds one comment per problem or warning, anchored on the cite. Each comment holds the verdict, the reason, any notes, the CourtListener link and the disclaimer.
  - If Brieflint comments already exist, it offers **Replace** or **Cancel**.
  - **Remove Brieflint comments** deletes them. It keeps any that have replies, and says how many it kept.
  - What happens with Track Changes on is checked before this is built (MANUAL_CHECK §5).
- **Status:** Open (approved for build 2026-12-20)
- **Track Changes amendment: Accepted 2026-12-20** (proposed as Review; approved with the amendments under "As approved" below).
  - **Findings (MANUAL_CHECK §5):**
    - Desktop, by hand: a check adds 73 revisions on fixture 1. Clear leaves 0, and the text stays unchanged.
    - Offline through Word's COM engine:
      - Reject All with marks present removes them without touching the text.
      - Accept All makes them ordinary marks, which Clear still removes.
      - Comments are not revisions.
      - **Risk found:** once marks are permanent, Clear with tracking on leaves formatting revisions. Rejecting those restores the highlight without its content control, and Brieflint can't remove that highlight any more.
  - **Proposed rule:** every Brieflint write to the document runs with tracking off, then restores the user's mode exactly (Off / TrackAll / TrackMineOnly). Writes are marking, Clear, adding comments and removing comments.
    - Uses `Document.changeTrackingMode`: WordApi 1.4, read/write, documented with no platform exception.
    - The mode is read and switched off in the same `Word.run` as the writes. It is restored in a `finally`, in a fresh `Word.run`, so it is also restored after an error or a cancelled check.
    - If restoring fails, the pane says "Brieflint couldn't turn Track Changes back on. Turn it on again in Review → Track Changes."
    - The batched-then-one-by-one fallback reads the mode once and restores it once, after the last write.
  - **Without WordApi 1.4:** marks are added as today. When the pane can tell tracking is on, it shows: "Track Changes is on: Brieflint's marks will appear as revisions. Use Clear highlights before accepting or rejecting changes." Without 1.4 it can't read the mode, so this notice is shown whenever 1.4 is missing.
  - **Comments** (WordApi 1.4) follow the same rule, so the mode is always readable where comments are offered.
  - **Unknowns:**
    - Word on the web is untested.
    - The COM engine isn't the add-in. The by-hand re-check in MANUAL_CHECK §5 confirms the add-in's behaviour.
    - The docs don't say whether a document-protection or co-authoring setting can refuse the mode change. If it does, the write goes ahead with tracking on and the pane shows the notice.
  - **As approved (amendments):**
    - **Per write batch, not per check.** One mark batch (the batched attempt plus its one-by-one fallback), one Clear, one comment add, one comment remove. The mode is restored right after each batch, so closing the pane or a crash in the middle of a check rarely leaves tracking off: nothing is written while results stream in. Replace is two batches: remove, then add.
    - **One shared helper, no overlap.** `withTrackingSuspended` (`addin/src/logic/tracking.ts`, used through `addin/src/word/tracking.ts`) runs batches one at a time through a queue. A Clear started during a mark batch waits, so it can't capture "Off" as the user's mode. Inner steps (the fallback's cleanup) call the unwrapped functions, so batches never nest.
    - **Restore exactly, but don't fight the user.** The mode captured at the start of a batch is restored in `finally`, after errors too. If the mode is no longer "Off" at the end (the user changed it during the batch), it is left alone.
    - **Co-authoring:** on Word on the web with co-authors, the mode applies to the whole document, so the off-window briefly affects the others too. Keeping batches short is the mitigation.
  - **Built (slice 7):**
    - Unit tests for the helper: both modes restored, Off untouched, restore after an error, the user's change kept, overlapping batches queued, a failed batch doesn't block the queue, suspend and restore failures reported. A source test checks that every module writing to the document uses the helper, and that the four write functions call it.
    - If tracking can't be turned off, the batch still runs and the pane says "Track Changes is on: Brieflint's marks appeared as revisions…".
    - **Wording change:** without WordApi 1.4 the notice reads "If Track Changes is on, Brieflint's marks will appear as revisions. Use Clear highlights before accepting or rejecting changes." The pane can't read the mode there, so it can't say that tracking *is* on.
    - **Comments:**
      - Each comment goes on the cite's content control if it still has one; otherwise the cite is found again by search.
      - A failed batch first removes reply-less Brieflint comments, which is only possible when there were none or Replace just removed them. Then it retries one by one.
      - Comments in footnote bodies are included when WordApi 1.5 is there, deduplicated by comment id.

## D42: The playground lives inside the add-in package (amends SPEC §11 layout)

- **Decision:**
  - The playground's code is in `addin/src/playground/`, built as a second webpack entry. That gives one `package.json`, one React, and the same lint, tsc and tests. `web/README.md` points there.
  - It uses the pane's own result components, with a 200,000-character cap on both the client and the server.
  - It has a privacy toggle and the "not legal advice, not a citator" disclaimer.
  - It keeps no text anywhere: not in localStorage, not in the URL.
- **Status:** Open (approved for build 2026-12-20)

## D43: Deployment details (fills in D4)

- **Decision:**
  1. **Space:** `deploy.yml` pushes to the Space's git repo using `HF_TOKEN` (a GitHub secret).
     - **What gets pushed is an explicit allow-list** of files from `backend/` (Dockerfile, `pyproject.toml`, `uv.lock`, `src/`, the Space README). It is never a copy of the folder.
     - The job fails if the staged tree holds anything outside the list. That covers `.env*`, `eval/`, `tests/`, fixtures and recordings.
  2. **Image:**
     - The NLI model is downloaded at build time, pinned to a revision, and loaded with `HF_HUB_OFFLINE=1`.
     - uvicorn runs with proxy headers on.
     - Secrets live only in the Space settings.
  3. **Production database:**
     - Production uses its **own Turso database**. The eval cache is a read-only snapshot for replays, and the Space never gets its credentials.
     - Groq day counts live in the production database.
     - The eval harness refuses to run against the production database URL (`BRIEFLINT_PROD_DB_URL` names it), and a test checks this.
  4. **Pages:** `deploy.yml` runs `wrangler pages deploy`, to production on `main` and to a preview for each PR. It uses `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` (GitHub secrets).
  5. **Manifest:** `manifest.xml` is built for each origin from `BRIEFLINT_PUBLIC_ORIGIN`, and each preview gets its own.
  6. **CORS:**
     - Allowed: the Pages production origin, `https://localhost:3000`, and previews matched by a regex anchored to this project's subdomain (`^https://[a-z0-9-]+\.<project>\.pages\.dev$`).
     - A test checks that a lookalike origin is refused.
     - Office web origins are left out only if the docs confirm that the pane's requests come from its own origin.
  7. **Slice 10 checks on the deployed Space** (added 2026-12-20). Record each result here:
     - A faked `X-Forwarded-For` (extra entries on the left, or a whole made-up header) can't get around the per-IP limit.
     - Two real clients (for example a phone on mobile data and a PC) get separate buckets.
     - The proxy's real SSE behaviour: whether events arrive one at a time or are buffered, and how long a quiet connection stays open (with heartbeats on and off).
     - None of these checks logs an IP. They are observed from the client side and from `/v1/budget`.
- **Built (slice 9):**
  - **deploy.yml** runs on `workflow_run` after CI passes for the same commit. Fork PRs never deploy.
    - Each job is skipped until its repository variables are set (`CF_PAGES_PROJECT`, `HF_SPACE`, `BRIEFLINT_API_BASE`).
    - Space staging is `backend/scripts/stage_space.py`. It copies a fixed list plus git-tracked `src/brieflint/**/*.py`, then refuses any other file in the staged tree (tested).
  - **Previews** deploy with `--branch=pr-<n>`, giving `https://pr-<n>.<project>.pages.dev` (Cloudflare docs: aliases are lowercased, other characters become hyphens).
    - A preview manifest gets its own add-in id and the name "Brieflint (preview)", so it can be sideloaded next to production.
  - **Departure from item 2, "proxy headers on":** uvicorn is *not* told to trust the proxy.
    - In uvicorn 0.57, `--forwarded-allow-ips="*"` makes `request.client` the *leftmost* X-Forwarded-For entry, which the client can forge (read in `uvicorn/middleware/proxy_headers.py`).
    - The app already takes the client IP from the rightmost entry itself (D39) and never uses `request.client` unless `BRIEFLINT_CLIENT_IP_HEADER=-`. uvicorn keeps its default of trusting proxy headers from 127.0.0.1 only.
  - **Model:** the NLI model is pinned to the frozen eval's revision (`6c749ce3…`, from `m5_frozen.json`). It is downloaded into the image and loaded from a local path with `HF_HUB_OFFLINE=1`.
  - **CORS previews (item 6):** `PAGES_SUBDOMAIN` gives `^https://[a-z0-9-]+\.<sub>\.pages\.dev$`, with the label escaped. It is the site's pages.dev label, not the project name: Cloudflare adds random characters to the subdomain if the name is taken (Pages docs). deploy.yml takes it from `CF_PAGES_SUBDOMAIN` too, falling back to the project name. A malformed name allows no previews. Tested with nine lookalike origins (suffix, prefix and port tricks, http, upper case, nested subdomain), all refused.
  - **Production database (item 3):** the guard is in `open_cache`, not in eval/. It refuses `BRIEFLINT_PROD_DB_URL` unless the caller passes `production=True`, and only the API server does. Every eval script, the CLI and the scripts get the refusal without each needing its own check. Tests cover `run_benchmark.py` and check that no eval script passes `production=True`.
  - **Local image smoke test (2026-12-20):** the Space tree was staged by `stage_space.py` (31 files), built with Docker, and run with `--network none` and no secrets.
    - The model loaded offline, and startup took about 23 s.
    - `/health` returned 200, and `/v1/budget` answered.
    - A privacy-mode check of `clean_excerpt.txt` streamed 12 citations and `done`. The citation count and not-checked count match the CLI. Everything else was "couldn't check", because there was no CourtListener token and the cache was empty.
    - The container log had no document text and no IPs.
    - Two changes came from the test: `--no-access-log` (uvicorn's access log prints the connecting IP), and `LITELLM_LOCAL_MODEL_COST_MAP=True` (LiteLLM otherwise fetches a price list from GitHub at startup).
    - Torch is the CPU build. The image holds about 2.4 GB: a 1.6 GB virtualenv and the 715 MB model.
  - **Open question for D4 (found 2026-12-20):** Hugging Face's Spaces overview now says Docker Spaces "require a paid plan to create: PRO for personal accounts". The free exception covers Gradio on ZeroGPU only. D4 assumed a free Docker Space. `DEPLOY_SETUP.md` step 1.1 has the owner check this before anything else. If it applies, the hosting choice comes back as a DECISIONS entry (a paid plan or another host); nothing is changed silently.
  - **Account setup** is in `DEPLOY_SETUP.md`: least-privilege tokens, and where each value lives. The GitHub *variables* are set last, because they arm `deploy.yml`.
  - Space *variables* are public (HF docs), so the Space gets only `CORS_ORIGINS` and `PAGES_SUBDOMAIN` as variables. Keys, the production database URL and token, and any non-default reserve or cap go in as secrets.
  - **Office origins (item 6): not settled by the docs.** Microsoft's pages say add-ins run in an iframe or webview under the same-origin policy, which implies the pane's requests carry its own origin. They never state the `Origin` header.
    - So Office origins are not added yet, and none are documented to add.
    - MANUAL_CHECK §14 records the real `Origin` header on desktop and web at slice 10. If it isn't the Pages origin, this entry is reopened.
- **Status:** Open (approved for build 2026-12-20)
