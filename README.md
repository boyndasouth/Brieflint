# Brieflint

A Microsoft Word add-in that checks the legal citations in a brief **before it is filed**:

- does the case exist?
- do the name, court and year match?
- does the quoted language actually appear in the opinion?
- does the opinion support the point it is cited for?

Every finding comes with evidence from the source opinion.

> **Not legal advice. Not a citator.** Brieflint helps you review citations. It does not tell you whether a case is still good law, and it can be wrong. Always read the cases you cite.

**Status:** early development. Done: M1 (case lookup and metadata, `brieflint check` CLI), M2 (Word add-in), M3 (quote checking) and M4 (proposition support). See [SPEC.md](SPEC.md) for the plan and [DECISIONS.md](DECISIONS.md) for departures from it.

## What it does not do

- **It is not a citator.** It does not say whether a case is still good law, because there is no negative-treatment data on the free tier.
- **Statutes, regulations and law reviews** are detected and listed as "not checked". They are not verified.
- **Non-US law** is not supported.
- **No AppSource / Marketplace listing.** You install it by sideloading, or from a public manifest URL.
- **No user accounts or sign-in.**
- **No legal advice.**
- **Westlaw and Lexis numbers** (e.g. `2019 WL 4639462`) can't be confirmed. CourtListener doesn't index them, so these citations are marked "unverifiable" and you should check them in Westlaw or Lexis.
- **Coverage gaps:** "not found on CourtListener" counts as a problem only in U.S. Reports and the federal reporters (F., F.2d–F.4th, F. Supp.–F. Supp. 3d). Elsewhere (state, regional and specialty reporters) it is only a warning, because CourtListener's coverage there is incomplete.

### Quote checking: how it works and its limits (M3)

- **Which quotes are checked:** a quotation (two or more words in quotation marks) belongs to the citation that follows it in the same sentence, or to the citation sentence right after it. A quote in a citation's parenthetical belongs to that citation. A short cite, *Id.* or *supra* checks its own quotes against the case it refers to. If the citation that would own a quote has a "See", "Cf." or "But see" signal, the pane says "Couldn't tell which case this quote is from" instead of guessing.
- **What passes:** the quote's words appear in the opinion, in order. Ellipses and bracketed changes (`[T]he`, `[appellate]`) are allowed, and so are differences in capitalization, punctuation, quotation marks, footnote markers and an omitted internal citation. Those pass with a note. A changed, added or removed word is a warning ("Quote differs from the opinion") and shows a word-by-word comparison. A quote of 8 or more words that can't be matched at all is a problem ("Quote not found in opinion"). Language found only in a dissent or concurrence is a warning.
- **Short quotes:** a quote under 8 words that doesn't match exactly isn't judged either way ("Quote too short to check reliably"). Below that length, unrelated text matches too often to tell (DECISIONS D14).
- **Cost:** each quoted case costs one CourtListener request the first time; the opinion text is then cached for good. At most 10 cases are fetched per check (`CL_MAX_OPINION_FETCHES_PER_CHECK`). Quotes past that limit, or past CourtListener's limits, read "Checking limit reached. Try again later." The summary line counts them.
- **Not detected:** block quotes set off by indentation, without quotation marks.
- **Where the words are:** the whole opinion is searched, so a quote from the wrong page still passes (pin cites aren't checked). When CourtListener has only a single "combined" text for a case, a quote from its dissent can't be told apart from the majority.

### Proposition checking: how it works and its limits (M4)

- **What is checked:** for each case citation, the statement it is cited for (the "claim"): its parenthetical, or else the sentence it ends, or for a citation sentence the sentence before it (DECISIONS D20). The opinion is split into passages and the 5 that best match the claim are compared with it, first by an automated comparison model that runs on the server, then, if that isn't sure, by an AI review (Groq). The AI is given only the claim, the citation and those 5 passages, never the rest of your brief.
- **What you see:** "supports" passes; "says otherwise" and "doesn't address this" are warnings. Each comes with the opinion passage it relied on, shown only if that exact text was found in the opinion, and which stage decided ("Automated comparison" or "AI review").
- **When it is a problem:** only when the AI says the case contradicts the claim and quotes a passage that is verified in the opinion, or when it says the case doesn't address the claim **and** none of the claim's key legal terms (e.g. "attorney fee", "prevailing party") appears anywhere in the opinion. The finding lists the terms searched and their hits (D22). The automated comparison alone never makes a problem.
- **Signals:** "Cf.", "See generally" and "Compare" are background cites: at most a warning. "But see", "But cf." and "Contra" are contrary authority and aren't checked. A case cited only inside "(quoting …)" isn't checked either (D21).
- **What isn't treated as a claim:** a parenthetical that only names a topic or a ruling ("(contrasting …)", "(affirming summary judgment for the defendant)") reads "Couldn't tell what statement this citation supports". A parenthetical is checked when it states a proposition ("(holding that …)", a quotation) or gives a ruling with its reason ("(denying certification where there was no evidence that receipts existed)") (D27). Docket numbers in a case name ("(No. 91-1003)") are read as part of the name, not as the claim (D28). An "Id." that refers back to the record ("App. 6. … See id.") isn't checked against a case either (D20).
- **Couldn't check:** if the AI review is unavailable (free-tier limits), its answer can't be verified, or the checking limit is reached, the citation reads "Couldn't check". The checking limit (10 cases per check, shared with quote checking) says so, and since fetched cases are saved, running the check again checks more citations (D19).
- **Depth:** `fast` checks existence, metadata and quotes (C1–C3); `full` (the default) adds propositions.
- **Limits:** a judgement call, not proof. A paraphrased claim can be missed or wrongly flagged; the AI is asked to quote one continuous span; a quote it shortens with "…" counts only if every piece has at least 6 words and all of them appear in order in the same passage (D26), and opinion text with OCR errors can't be verified, so those read "Couldn't check". Check every warning yourself.

### Data handling

- **Your document:** paragraphs are sent to the backend for one check and are never stored or logged. The server logs only counts, IDs, timings and verdicts. The cache holds only public CourtListener data (case records and opinion text).
- **AI review (Groq):** receives one claim sentence plus 5 opinion passages per call, never the whole brief. Groq's [data terms](https://console.groq.com/docs/your-data) (read 2026-12-15) say it does not retain inference data by default, but may log inputs and outputs for up to 30 days to troubleshoot errors or investigate abuse. Zero Data Retention can be turned on in Groq's Data Controls; turn it on for any deployment.
- **Gemini fallback: off by default** (`GEMINI_FALLBACK=false`). On Google's free tier, prompts may be used to improve Google's products, and claims are client text. With it off, if Groq fails the proposition reads "Couldn't check". **The Gemini fallback is untested:** no live Gemini call has succeeded (DECISIONS D25), so don't turn it on in a deployment.
- **Privacy mode** (API option `privacy_mode`, CLI `--privacy-mode`; the pane switch comes in M6): no AI calls at all, enforced on the server. Propositions the automated comparison can't decide read "Couldn't check".

### Stretch goals (not in v1)

- Pin-cite checking (C5).
- Block quotes without quotation marks (indented paragraphs).
- A case-name search fallback for Westlaw/Lexis citations. It would spend the scarce CourtListener request budget, so it isn't built yet.

### Reading the benchmark numbers

- **Some flags on "clean" citations are real slips in the source briefs.** LePhantomCite labels only the errors its authors injected. A real brief's own mistakes stay labelled clean, so Brieflint's correct catches count as false alarms in the headline rate. Examples from the tuning split: the *Apple* quote reads "would [have] been lost" where the opinion says "would be lost", and the *Memco* "quotation" rewords the opinion's sentence. The headline false-alarm rate keeps them. Suspected label errors are listed one by one, with a second rate that leaves them out (DECISIONS D32, D33).
- **Many clean citations can't be checked from an excerpt.** On the tuning split, 82 of 455 clean citations could be checked. Most of the rest (321) are short cites such as "*Id.* at 5" or "925 F.3d at 1345" whose full citation was cut off when the brief was split into excerpts. In a whole brief the full citation is usually present.

<!-- m5-results:start -->
## Benchmark results (LePhantomCite, held-out `eval` split)

Stratified subset of the paper's test split: 156 of 156 planned excerpts (seed 20261216, DECISIONS D30), 892 case citations. Rules frozen at `424d51f686ea` (D33); judge `groq/openai/gpt-oss-120b`, temperature 0, prompt `fc4da67c3347f980`. A cite counts as caught when its verdict is `problem` or `warning`. Rates show a Wilson 95% interval.

### Recall by hallucination category

| Category | Meant to be caught by | Labelled cites | Checked (coverage) | Recall on checked cites (95% CI) | Caught by intended check | Caught by another check | Missed, intended check ran | Missed, intended check didn't run | End-to-end recall, per citation (95% CI) |
|---|---|---|---|---|---|---|---|---|---|
| Non-existent citation | C1 existence | 31 | 31/31 | 100.0% (89.0–100.0) | 31 | 0 | 0 | 0 | 100.0% (89.0–100.0) |
| Case name mismatch | C2 metadata | 57 | 49/57 | 98.0% (89.3–99.6) | 44 | 4 | 0 | 1 | 84.2% (72.6–91.5) |
| Verbatim misquote | C3 quote | 41 | 12/41 | 50.0% (25.4–74.6) | 3 | 3 | 0 | 6 | 14.6% (6.9–28.4) |
| Content misrepresentation | C4 proposition | 51 | 32/51 | 84.4% (68.2–93.1) | 26 | 1 | 2 | 3 | 52.9% (39.5–65.9) |
| Incorrect pincite (out of scope) | C5 pinpoint (not built) | 46 | 34/46 | 52.9% (36.7–68.5) | 0 | 18 | 0 | 16 | 39.1% (26.4–53.5) |

Unit: the citation. The paper's unit is the hallucinated segment (paper p. 8), so its numbers are not the same measurement.

#### Labelled cites that couldn't be checked (not counted as misses or passes)

| Not checked because | Non-existent citation | Case name mismatch | Verbatim misquote | Content misrepresentation | Incorrect pincite |
|---|---|---|---|---|---|
| ambiguous (several cases at this cite) | 0 | 4 | 0 | 1 | 1 |
| evidence not verifiable | 0 | 0 | 0 | 1 | 0 |
| full cite cut from the excerpt | 0 | 4 | 25 | 15 | 11 |
| not extracted | 0 | 0 | 4 | 2 | 0 |

### False alarms on clean citations

| | Clean cites | Checked | Problem rate (95% CI) | Warning rate (95% CI) |
|---|---|---|---|---|
| **Headline** (only `optional` spans excluded) | 648 | 312 | 9.9% (7.1–13.8) | 30.8% (25.9–36.1) |
| Secondary: excluding suspected label errors | 638 | 302 | 7.0% (4.6–10.4) | 31.8% (26.8–37.2) |

Clean cites not checked: {'C4 uncertain (no decision)': 1, 'Westlaw/Lexis cite': 23, 'ambiguous (several cases at this cite)': 57, 'evidence not verifiable': 11, 'full cite cut from the excerpt': 237, "reporter CourtListener doesn't cover": 7}. Of those, 57 show an "ambiguous citation" warning in the product.

#### Review of clean-cite problems (D33)

22 clean-cite problems reviewed (9 proposition-check (C4) problems: never label errors under D33): 10 LABEL_ERROR, 1 BRIEF_SLIP, 11 BRIEFLINT_BUG. 1 CourtListener request was used for the review.

- **LABEL_ERROR**: the excerpt's cite is wrong and D33's evidence shows it; excluded from the secondary rate only.
- **BRIEF_SLIP**: the brief is wrong but D33's strict evidence doesn't apply; stays in both rates.
- **BRIEFLINT_BUG**: Brieflint is wrong; stays a false alarm in both rates.

Suspected label errors, excluded from the secondary rate only (rule frozen in D33): 7 wrong cite in the brief, 3 short form of labelled error.

*wrong cite in the brief*

- row 145, `587 U.S. 460`: not found (Miller v. Alabama is 567 U.S. 460 (live lookup))
- row 161, `481 F. 2d 946`: not found (Sherar v. Cullen is 481 F.2d 945; 481 F.2d 946 returns 404 (live lookup))
- row 271, `216 F.3d 659`: name and year mismatch (lookup shows United States v. Andreas (2000) at the cite; Vela v. City of Houston is 276 F.3d 659 (live lookup))
- row 78, `873 F.2d 701`: name mismatch (lookup shows Jalil v. Avdel Corp. at the cite (cached))
- row 191, `489 U.S. 379`: not found (City of Canton v. Harris is 489 U.S. 378 (cached lookup))
- row 170, `122 F.3d 191`: name and year mismatch (lookup shows United States v. Mitchell (1997) at the cite; Jordahl v. Democratic Party of Va. is 122 F.3d 192 (live lookup))
- row 286, `687 F.3d 671`: name mismatch (lookup shows Petrofac, Inc. v. DynMcDermott (cached); the brief names United States v. Braswell)

*short form of labelled error*

- row 128, `Id.`: name mismatch (inherited) (short form of 581 F.3d 1115, labelled case_name_mismatch; Contreras is 581 F.3d 1163 (live lookup))
- row 128, `Id.`: name mismatch (inherited) (second Id. short form of the same labelled cite)
- row 128, `581 F.3d at 1164`: name mismatch (inherited) (short form of the same labelled cite)

Other reviewed problems (they stay false alarms in both rates):

- row 260, `Id.`: BRIEF_SLIP: the quote is the citing court's holding; the brief's Id. points to Village of Oakwood
- row 45, `462 B.R. 283`: BRIEFLINT_BUG (B1): docket numbers in the extracted name (same case: In re DiMare)
- row 82, `516 F.3d 1024`: BRIEFLINT_BUG (B2): 'P&V. Enters.' vs 'P & v Enterprises' (same case)
- row 176, `id.`: BRIEFLINT_BUG (B3): Id. refers to the record (Page ID), tied to a case
- row 176, `Id.`: BRIEFLINT_BUG (B3): Id. refers to the record (Page ID), tied to a case
- row 102, `Id.`: BRIEFLINT_BUG (B3): Id. refers to 118 Cong. Rec., tied to an earlier case cite
- row 247, `Id.`: BRIEFLINT_BUG (B4): Id. after an unresolvable cite (Three Boys Music, 618 N.Y.S.4th 372) skipped back to Apple Computer
- row 280, `552 U.S. 985`: BRIEFLINT_BUG (B5): cert. denied order: printed in U.S. Reports, not indexed by CourtListener
- row 284, `62 Bus. Law. 1233`: BRIEFLINT_BUG (B6): law review cite treated as a reporter
- row 3, `384 U.S. 436`: BRIEFLINT_BUG (B7): quote belongs to the cite before it (Mayor of Baltimore v. Porter) in list-style text
- row 247, `676 F.3d 841`: BRIEFLINT_BUG (B7): long quote is Cavalier's, with a sentence spliced into it; only 'must go to the jury' is L.A. Printex's
- row 191, `489 U.S. at 390`: BRIEFLINT_BUG (B8): valid pincite inside City of Canton (378-); inherited the full cite's first-page error

#### Known post-freeze bugs (not fixed in this run)

- B1: Docket numbers end up in the extracted case name.
- B2: The name comparison trips on punctuation ('P&V.' vs 'P & v').
- B3: An Id. that refers to the record or to legislative history is tied to a case.
- B4: An Id. after an unresolvable (fake) cite skips back to an earlier case.
- B5: Cert. denied and other subsequent-history U.S. cites are looked up as cases.
- B6: Journal (law review) cites are treated as reporters.
- B7: Quote attribution fails in list-style text and with spliced nested quotes.
- B8: A short form inherits its full cite's first-page error even when its pincite is valid.
- B9: The backend limiter's sync with CourtListener's usage report only adds usage, so a long-running server refuses requests CourtListener allows (D36; fixed after the report, D37).

#### Known limitations

- Off-by-one first pages (City of Canton 489 U.S. 378, Jordahl 122 F.3d 192, Sherar 481 F.2d 945) give 'not found' or a wrong case where a 'did you mean' suggestion would help. M6 candidate, no rule change.

#### Warnings on clean cites, by cause

153 warnings on clean cites, 96 of them on checked cites (the warning rate's numerator).

| Cause (check: reason) | Count | Examples (row, cite) |
|---|---|---|
| C1: several cases at this cite (cite not checked, outside the rate) | 57 | 114 `293 F.3d 175`; 73 `396 F.3d 53` |
| C4: the opinion doesn't address the statement | 42 | 73 `509 U.S. 544`; 265 `80 F.3d 501` |
| C3: quote close but not exact | 14 | 63 `492 U.S. 136`; 161 `447 U.S. 752` |
| C2: case name only partly matches | 12 | 7 `415 F.3d 24`; 96 `479 F.3d 875` |
| C1: not found, in a reporter CourtListener covers poorly | 8 | 158 `209 CMR 32`; 280 `128 S.Ct. 464` |
| C2: year differs | 5 | 347 `353 U.S. 222`; 230 `581 F.3d 849` |
| C3: quote not found (weak) | 4 | 265 `370 F.3d 1`; 161 `303 U.S. 197` |
| C3: quote's owner unclear + C4: the opinion doesn't address the statement | 3 | 240 `172 S.W.3d 603`; 7 `id.` |
| C4: weak contradiction | 3 | 314 `224 F. Supp. 934`; 20 `254 Kan. 870` |
| C2: case name couldn't be compared + C4: the opinion doesn't address the statement | 2 | 78 `446 F.3d 541`; 78 `Id. at 550` |
| C2: case name only partly matches + C2: year differs | 1 | 89 `340 U.S. 147` |
| C2: case name only partly matches + C3: quote close but not exact | 1 | 239 `Id. at 944` |
| C2: year differs + C3: quote close but not exact + C3: quote not found (weak) | 1 | 173 `Id.` |

### Excerpts, cascade and cost

| Metric | Value |
|---|---|
| Excerpt-level accuracy (any hallucination flagged / none), subset | 73.7% (66.3–80.0) (n = 156) |
| Excerpt-level accuracy, re-weighted to the split's group sizes | 61.0% |
| C4 decided by: deterministic / NLI / LLM | 1% / 27% / 72% (n = 324) |
| Verdict set by a finding from: deterministic / NLI / LLM | 51% / 13% / 36% (n = 549) |
| Judge answers downgraded by evidence checks | 18 of 237 calls {'ellipsis_short': 4, 'evidence_unverified': 14} |
| Latency per excerpt, p50 / p95 | 12.5 s / 54.1 s |
| Latency per citation, p50 / p95 | 2.90 s / 14.75 s |
| CourtListener requests per 100 citations | 44.7 |
| LLM tokens per 100 citations (in / out) | 34130 / 12224 |
| Rows discarded and retried (budget or provider limits) | 16 discards over 2 rows |

Latency leaves out waiting on the CourtListener limiter and the spacing between judge calls, and was measured on a laptop (D32 item 8). The run sent lookups row by row (D36), so rows with uncached cites include their lookup request.

### Ablations (labelled cites caught, end to end; clean-cite rates on checked cites)

| Level | Non-existent citation | Case name mismatch | Verbatim misquote | Content misrepresentation | Incorrect pincite | Clean cites: problem | Clean cites: warning |
|---|---|---|---|---|---|---|---|
| 1. Existence (≈ CourtListener alone) | 31/31 | 3/57 | 0/41 | 0/51 | 0/46 | 2.2% (1.1–4.5) | 2.5% (1.3–4.9) |
| 2. + metadata | 31/31 | 47/57 | 2/41 | 5/51 | 5/46 | 5.6% (3.5–8.6) | 8.6% (6.0–12.2) |
| 3. + quote fidelity | 31/31 | 47/57 | 4/41 | 5/51 | 6/46 | 6.8% (4.5–10.1) | 14.5% (11.1–18.8) |
| 4. + NLI (privacy mode) | 31/31 | 47/57 | 7/41 | 21/51 | 12/46 | 9.0% (6.0–13.3) | 45.9% (39.8–52.2) |
| 5. + LLM judge (full) | 31/31 | 48/57 | 6/41 | 27/51 | 18/46 | 9.9% (7.1–13.8) | 30.8% (25.9–36.1) |

### Paper baselines (recall by type)

From Liu, Stammbach, Henderson, "Who Checks the Citations? Benchmarking Legal Hallucination Detection", arXiv 2606.21155v3 (CC BY 4.0), Table A6, p. 29 (Table 8 in the HTML version), agentic setting. Their unit is the hallucinated segment and their run covers the full 390-excerpt test split; ours is the citation on the stratified subset. The paper doesn't say what its ± values are. It reports no false-positive rate on clean citations in general, so that cell is blank.

| Category | **Brieflint, per citation**, end-to-end | Gemini 2.5 Flash, **per segment** | GPT-5, **per segment** | GPT-OSS 120B, **per segment** | Qwen3-8B, **per segment** | Qwen3.6-27B, **per segment** | Claude Code with Opus 4.8 †, **per segment** |
|---|---|---|---|---|---|---|---|
| Non-existent citation | 100.0% (89.0–100.0) | 100.0±0.0 | 100.0±0.0 | 83.9±14.7 | 58.1±18.5 | 100.0±0.0 | 93.5±8.6 |
| Case name mismatch | 84.2% (72.6–91.5) | 100.0±0.0 | 100.0±0.0 | 84.2±10.0 | 49.1±15.2 | 96.5±4.7 | 83.8±9.9 |
| Verbatim misquote | 14.6% (6.9–28.4) | 78.6±12.8 | 95.2±6.1 | 42.9±15.8 | 31.0±14.3 | 64.3±14.8 | 71.7±7.9 |
| Content misrepresentation | 52.9% (39.5–65.9) | 60.3±8.6 | 83.2±6.4 | 51.1±8.4 | 45.8±9.0 | 48.9±8.7 | 66.4±4.5 |
| Incorrect pincite | 39.1% (26.4–53.5) | 18.9±10.2 | 52.8±16.1 | 26.4±12.5 | 18.9±9.8 | 50.9±13.7 | 3.6±14.0 |

<!-- m5-results:end -->

## Repository layout

| Path | What |
|---|---|
| `backend/` | Python 3.12 FastAPI service and `brieflint` CLI (uv) |
| `addin/` | Word task pane add-in (React, TypeScript, Fluent UI v9, XML manifest) |
| `web/` | Public playground (placeholder until M6) |
| `eval/` | LePhantomCite benchmark harness (data in `eval/data/`, gitignored) |

## Development

Backend (from `backend/`):

```
uv sync
uv run pytest -q
uv run uvicorn brieflint.api:app --reload --port 8000
```

Add-in (from `addin/`):

```
npm install
npx office-addin-dev-certs install   # one time; accept the prompt
npm run dev-server                    # https://localhost:3000
npm start                             # sideload into Word desktop
```

On Word on the web: **Insert → Add-ins → Upload My Add-in →** `addin/manifest.xml`.

Copy `.env.example` to `.env` and fill in the values. Never commit `.env`.

### Run the add-in locally (Windows)

The pane is served from `https://localhost:3000`. It calls the API on that same origin (`/api/v1/...`), and the dev server forwards `/api` to the backend on `http://localhost:8000`. The browser never talks to the backend directly, so there's no mixed-content or CORS trouble in Word desktop or in Word on the web.

One-time setup:

1. Copy `.env.example` to `.env` in the repo root and set `COURTLISTENER_TOKEN`. Without it every case citation comes back "Couldn't check".
2. In PowerShell, from `addin\`: `npm install`, then `npx office-addin-dev-certs install`. Accept the Windows certificate prompt.
3. From `backend\`: `uv sync`.

Each session, open two terminals.

**Terminal 1: backend.** From `backend\`:

```
uv run uvicorn brieflint.api:app --port 8000
```

Check it with `http://localhost:8000/v1/health`, which should show `{"status":"ok",...}`. Lookups are cached in `%LOCALAPPDATA%`, the same cache as the CLI, so re-checking a document costs no CourtListener requests.

**Terminal 2: add-in.**

- **Word desktop.** From `addin\`, run `npm start`. It starts the dev server, sideloads `manifest.xml`, and opens Word. Open a document, then **Home → Check citations** (in the Brieflint group). When you're done, run `npm stop` to stop the dev server and remove the sideloaded add-in.
- **Word on the web.** From `addin\`, run `npm run dev-server`, then open `https://localhost:3000/taskpane.html` once in the same browser. It should load without a certificate warning. Then:
  1. Open a document on word.cloud.microsoft (or office.com).
  2. Go to **Home → Add-ins → More Add-ins → My Add-ins → Upload My Add-in** (older layouts: **Insert → Add-ins**), and choose `addin\manifest.xml`.
  3. Then **Home → Check citations** (in the Brieflint group).
  - The upload lasts for that browser session. Upload it again in a new session.
  - If the browser asks whether the site may reach devices on your local network, allow it. The pane comes from `localhost`.

Optional environment variables for the add-in build:

| Variable | Default | Use |
|---|---|---|
| `BRIEFLINT_API_TARGET` | `http://localhost:8000` | Where the dev server forwards `/api` |
| `BRIEFLINT_WAKE_TIMEOUT_MS` | `120000` | How long the pane waits for the server on open before showing an error |
| `BRIEFLINT_API_BASE` | `/api/v1` | API base URL baked into the build (the production backend in M6) |

Fixture documents for a manual run are in `fixtures/word/`. See its README for the matching CLI commands.

Add-in checks: `npm test`, `npm run lint`, `npx tsc --noEmit`, `npm run build`. **On Windows, run `npm test` from a path with an upper-case drive letter** (`C:\...`, as PowerShell gives you). If the working directory is spelled `c:\...` (some editor terminals do this), vitest loads twice and every suite fails with "Cannot read properties of undefined (reading 'config')".

### Add-in behaviour and known limits (M2)

- **Check document** reads every body paragraph, including table cells, and sends them to the backend. The pane lists results by verdict, problems first. A citation Brieflint couldn't check reads "Couldn't check: <reason>". That isn't a finding against the citation.
- **Marking the document:** each found citation is wrapped in a hidden content control tagged `brieflint:<check_id>:<citation_id>`. Problems are highlighted red and warnings yellow. Clicking a result selects its citation. If the citation can't be found, the result says "Couldn't find this citation in the document".
- **Clear highlights** removes Brieflint's content controls (keeping the text) and puts back the highlight each citation had before. Two exceptions:
  - After the pane is reloaded, it can only remove Brieflint's red or yellow highlight. It leaves other highlighting alone.
  - A citation that had several highlight colours gets none.
- **Quotes (M3):** a quote that differs or isn't found shows under its citation. You see your brief's text with the words that aren't in the opinion struck through, the opinion's text with the words that aren't in your brief underlined, and a link to the opinion on CourtListener.
- **Propositions (M4):** under a citation with a proposition warning or problem, the pane shows what your brief says, the opinion passage (only if verified), the key terms searched with their hits, why, which stage decided, and a link. The summary line counts propositions not checked because of the checking limit.
- **Not in M2–M4:** footnotes and Word comments (M6). The pane uses WordApi 1.1 only, and its footer shows which requirement sets the host supports. Track Changes behaviour is being checked (see `fixtures/word/MANUAL_CHECK.md`).

## License

MIT. See [LICENSE](LICENSE). The LePhantomCite dataset is CC BY 4.0 and is not included in this repo.
