# eval/ — LePhantomCite benchmark harness

- `run_benchmark.py`: resumable runner (M5).
- `report.py`: builds tables in `reports/` (M5). README results come only from `reports/`.
- `data/`: gitignored. Download the dataset here (see DECISIONS D3 for the license and steps).

## Getting the data

Dataset: <https://huggingface.co/datasets/ai-law-society-lab/Legal_Phantom_Citation> (license: CC BY 4.0).

```
uv run --project backend --with huggingface_hub hf download \
  ai-law-society-lab/Legal_Phantom_Citation --repo-type dataset --local-dir eval/data/lephantomcite
```

Do not commit anything under `data/`.

## M1 diagnostics

- `m1_reporter_probe.py`: one live run on 50 `aux_train` rows (fake-reporter question, DECISIONS D3/D7). Report: `reports/m1_reporter_probe.json`.
- `m1_clean_breakdown.py`: why clean citations aren't `verified`. It replays the same rows from a **copy** of the cache with no live calls. Counts go to `reports/m1_clean_breakdown.json`; per-citation detail (dataset text) goes to `data/derived/` (gitignored).
- Eval-only preprocessing (DECISIONS D10-P7): `*` markdown emphasis is removed from the dataset text before extraction.

## M1 results: clean citations, before and after (final)

152 citations labelled clean in the M1 probe sample (`aux_train`, seed 20261214, 50 rows). Replayed from cache with no live calls; counts come from `reports/m1_clean_breakdown.json` (final row) and DECISIONS D9/D10.

| | problem | warning | unverifiable | missed by extraction |
|---|---|---|---|---|
| Probe run (M1 code before D9) | 15 | 19 | 28 | 4 |
| After D9 + evidence fix | 16 | 17 | 27 | 4 |
| After D10 (final M1) | 1 | 18 | 37 | 4 |

- **The final `problem`** is the Beros typo in the source brief (see below). That's a correct catch, so there are 0 false-positive problems.
- **`unverifiable`:**
  - 27 short cites whose full cite isn't in the excerpt;
  - 10 Westlaw/Lexis cites (D10-P1).
- **`warning`:**
  - 12 ambiguous cites, where CourtListener lists one case as several decisions with different dates or names (kept by the D10-P5 guard);
  - 2 "not found" outside the well-covered reporters (D10-P2);
  - 4 year or partial-name differences.

## M3 diagnostics: quote checking (C3) live sample

**This is a rough signal, not a headline number.** It covers 20 checked misquotes and 51 checked clean quotes from `aux_train` (D3), so one quote moves recall by 5 points. M5 reports C3 on the eval split.

- `m3_c3_sample_plan.py` (offline): picks 19 misquote rows whose misquote can be checked (the quote is attached to a cite whose full cite is in the excerpt) and 20 clean rows that contain quotation marks. Seeds are 20261216 and 20261215. It cut misquote rows until the cost estimate was at most 60 requests. Output: `reports/m3_c3_sample_plan.json`.
- `m3_c3_sample_run.py` (live, hard cap of 60 requests): the full pipeline. Output: `reports/m3_c3_sample.json`, which keeps row numbers and quote offsets but no text. Responses are cached, so a rerun is free except for the cases that the cap cut off.
- Run on 2026-12-15 with the D14 thresholds unchanged: **60 requests** (2 Citation Lookup, 51 opinions, 7 retries after 429s). The cap cut off 4 clean quotes.

How often misquotes can be checked at all: of the 127 misquotes in `aux_train`, **68 (53.5%) can't be checked because the excerpt cuts off the full cite** (a short cite with nothing to resolve to). 45 can be checked, 8 have no owning cite, 5 have an ambiguous owner and 1 isn't in quotation marks.

| Misquotes (23 in the sample) | count |
|---|---|
| problem | 4 |
| warning | 16 |
| pass | 0 |
| unknown: no owning citation / case not resolved | 2 / 1 |

All 20 checked misquotes were flagged. Every diff shows the dataset's word swaps (for example, "trier"→"finder" and "unexpected"→"unanticipated"). Most are warnings rather than problems because one or two swapped words keep the match score at 80 or above (D14).

| Clean quotes (152 in the sample) | count |
|---|---|
| pass | 41 |
| warning | 6 |
| problem | 4 |
| unknown: no owning citation | 50 |
| unknown: full cite cut from the excerpt | 33 |
| unknown: case not resolved (C1) | 8 |
| unknown: owned by a statute or other non-case cite | 4 |
| unknown: checking limit reached | 4 |
| unknown: too short / owner ambiguous | 1 / 1 |

The 10 clean-quote alarms, one by one (D7-style guard):

| Row (line) | Result | Cause | Whose error |
|---|---|---|---|
| 335 | problem | The quote comes from the record ("(App. at 202 n.3)", in a footnote merged into the text), but it was attached to Freeman | Brieflint: owner (D15) |
| 226 | problem | The quote comes from the PSR ("the PSR … noted that"), but it was attached to the case cited after the next quote | Brieflint: owner (D15) |
| 74 | problem | The quote comes from the district court's order (cited "A12."), but it was attached to the preceding case | Brieflint: owner (D15) |
| 277 | problem | "Id." was resolved to Mullane, which is cited only inside a "(quoting in part …)" parenthetical, instead of Freeman | Brieflint: Id. resolution |
| 335 | warning | `th[is] [declaratory] claim[]`: empty brackets (letters removed) weren't treated as an alteration | Brieflint: brackets (D14) |
| 206 | warning | `produce[s]`: a bracketed suffix wasn't treated as an alteration | Brieflint: brackets (D14) |
| 247 | warning | "benefitted" vs "benefited": a spelling variant | Brieflint: arguably a pass with a note |
| 122 | warning | Bostic: the brief drops "to be" from "is to be performed", with no ellipsis | The brief (correct catch) |
| 109 | warning | Elkind: the brief puts "not" inside the quotation marks; the opinion doesn't have it there | The brief (correct catch) |
| 300 | warning | Doe v. A Corp.: the brief adds "his" ("adjudication of his rights") | The brief (correct catch) |

**All 4 clean-quote problems are Brieflint false alarms**, and these must be fixed before M5. 3 of the 6 warnings are real misquotes in the source briefs. No thresholds were changed based on this run. The fixes are proposed for a decision and not yet built.

## Dataset notes: labelling errors we found

These citations are labelled clean in LePhantomCite, but they are mistakes in the source brief. Brieflint flags them correctly, so they are **not** counted as false positives (`KNOWN_LABEL_ERRORS` in `m1_clean_breakdown.py`). They should be reported to the dataset authors, as their README asks.

| Split | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train | United States v. Beros, 833 F.2d 445, 460 (3d Cir. 1987) | Wrong first page: Beros is at **833 F.2d 455**. At 833 F.2d 445 CourtListener has Diggs v. Owens. | Citation Lookup, 2026-12-15: `833 F.2d 445` → Charles Diggs v. David Owens (1987-11-06); `833 F.2d 455` → The United States v. James Beros, Titus McCue … Appeal of James M. Beros |

Also worth reporting, but not scored as errors:
- `2020 WL 1391973` (an amicus brief) and `2016 WL 7667935` (an F.R.B. agency order) are listed in `citations_in_segment` but aren't case citations.
- "FRB Interpretive Letter, 1996 WL 473986 (Dec. 20, 2016)": the year doesn't match its own WL number.
