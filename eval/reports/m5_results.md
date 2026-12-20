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

