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
| Secondary: excluding suspected label errors | 648 | 312 | 9.9% (7.1–13.8) | 30.8% (25.9–36.1) |

Clean cites not checked: {'C4 uncertain (no decision)': 1, 'Westlaw/Lexis cite': 23, 'ambiguous (several cases at this cite)': 57, 'evidence not verifiable': 11, 'full cite cut from the excerpt': 237, "reporter CourtListener doesn't cover": 7}. Of those, 57 show an "ambiguous citation" warning in the product.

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

Latency leaves out waiting on the CourtListener limiter, the spacing between judge calls and the batched lookup pass, and was measured on a laptop (D32 item 8).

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

