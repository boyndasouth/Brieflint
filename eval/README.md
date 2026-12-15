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

## Dataset notes: labelling errors we found

These citations are labelled clean in LePhantomCite, but they are mistakes in the source brief. Brieflint flags them correctly, so they are **not** counted as false positives (`KNOWN_LABEL_ERRORS` in `m1_clean_breakdown.py`). They should be reported to the dataset authors, as their README asks.

| Split | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train | United States v. Beros, 833 F.2d 445, 460 (3d Cir. 1987) | Wrong first page: Beros is at **833 F.2d 455**. At 833 F.2d 445 CourtListener has Diggs v. Owens. | Citation Lookup, 2026-12-15: `833 F.2d 445` → Charles Diggs v. David Owens (1987-11-06); `833 F.2d 455` → The United States v. James Beros, Titus McCue … Appeal of James M. Beros |

Also worth reporting, but not scored as errors:
- `2020 WL 1391973` (an amicus brief) and `2016 WL 7667935` (an F.R.B. agency order) are listed in `citations_in_segment` but aren't case citations.
- "FRB Interpretive Letter, 1996 WL 473986 (Dec. 20, 2016)": the year doesn't match its own WL number.
