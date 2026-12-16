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

**This is a rough signal, not a headline number.** It covers about 20 checked misquotes and about 50 checked clean quotes from `aux_train` (D3), so one quote moves misquote recall by 5 points. M5 reports C3 on the eval split.

- `m3_c3_sample_plan.py` (offline): picks 19 misquote rows whose misquote can be checked (the quote is attached to a cite whose full cite is in the excerpt) and 20 clean rows that contain quotation marks. Seeds are 20261216 and 20261215. It cut misquote rows until the cost estimate was at most 60 requests. Output: `reports/m3_c3_sample_plan.json`.
- `m3_c3_sample_run.py` (live, with a hard request cap): the full pipeline. The reports keep row numbers and quote offsets, never the text. Responses are cached, so a rerun costs only what isn't cached yet.
  - **v1** (`reports/m3_c3_sample_v1.json`, M3 code before D17/D18): **60 requests** (2 Citation Lookup, 51 opinions, 7 retries after 429s). The cap cut off 4 cases.
  - **v2** (`reports/m3_c3_sample.json`, with D17/D18 and the limiter fix): replayed from the cache, plus **4 live requests** for the cases v1 skipped. 0 × 429.
- The D14 thresholds are unchanged in both runs.

How often misquotes can be checked at all: of the 127 misquotes in `aux_train`, **68 (53.5%) can't be checked because the excerpt cuts off the full cite** (a short cite with nothing to resolve to). 45 can be checked, 8 have no owning cite, 5 have an ambiguous owner and 1 isn't in quotation marks.

| Misquotes | v1 | v2 |
|---|---|---|
| quotes in the sample | 23 | 23 |
| checked | 20 | 19 |
| problem | 4 | 4 |
| warning | 16 | 15 |
| pass | 0 | 0 |
| unknown: no owning citation | 2 | 3 |
| unknown: case not resolved (C1) | 1 | 1 |

In v1 and v2, every checked misquote was flagged, and each diff shows the dataset's word swaps (for example, "trier"→"finder"). Most are warnings rather than problems because one or two swapped words keep the score at 80 or above; this is revisited at M5. The one misquote lost in v2 (row 335) is next to a footnote that the dataset text splices into the middle of the sentence ("2 As the district court held, … (App. at 202 n.3)"). Because of that, D17's record rule treats the quote as the record's, even though "Freeman, 56 F.3d at 1400" follows it directly.

| Clean quotes | v1 | v2 |
|---|---|---|
| quotes in the sample | 152 | 154 |
| checked | 51 | 45 |
| pass | 41 | 41 |
| warning | 6 | 4 |
| **problem** | **4** | **0** |
| unknown: no owning citation (incl. record sources, D17) | 50 | 69 |
| unknown: full cite cut from the excerpt | 33 | 28 |
| unknown: case not resolved (C1) | 8 | 6 |
| unknown: owned by a statute or other non-case cite | 4 | 4 |
| unknown: checking limit reached | 4 | 0 |
| unknown: too short / owner ambiguous | 1 / 1 | 1 / 1 |

"Clean" means the owning cite is labelled clean. D17 changes some owners, so the count moves from 152 to 154.

Clean-quote alarms, one by one (D7-style guard):

| Row (line) | v1 | v2 | Cause | Whose error |
|---|---|---|---|---|
| 335 | problem | none (record) | The quote comes from the record ("(App. at 202 n.3)") | Brieflint, fixed by D17 item 1 |
| 226 | problem | none (no owner) | A PSR quote, then a second quote, then the case cite | Brieflint, fixed by D17 items 1–2 |
| 74 | problem | none (no owner) | "Id. Here, the District Court found that …" (record: "A12.") | Brieflint, fixed by D17 items 1 and 3 |
| 277 | problem | none (passes against Freeman) | "Id." after "(quoting in part Mullane …)" was resolved to Mullane | Brieflint, fixed by D17 item 4 |
| 266 | (cap reached) | none (record) | "Id." refers back to "Br. App’x 23", a record cite | Brieflint, fixed by D17 item 1 (found in the v2 replay) |
| 335 | warning | pass | `th[is] [declaratory] claim[]` | Brieflint, fixed by D18 item 1 |
| 206 | warning | pass | `produce[s]` | Brieflint, fixed by D18 item 1 |
| 247 | warning | pass, with a note | "benefitted" vs "benefited" | Brieflint, fixed by D18 item 2 |
| 122 | warning | warning | Bostic: the brief drops "to be" from "is to be performed", with no ellipsis | The brief (a correct catch) |
| 109 | warning | warning | Elkind: the brief puts "not" inside the quotation marks | The brief (a correct catch) |
| 300 | warning | warning | Doe v. A Corp.: the brief adds "his" | The brief (a correct catch) |
| 114 | (cap reached) | warning | Apple: "would [have] been lost", but the opinion says "would be lost", so the unbracketed "been" is changed | The brief (a correct catch) |

**v2 has 0 false alarms on clean quotes.** The 4 warnings are real differences in the source briefs. These rows are labelled clean in LePhantomCite, which labels hallucinated quotes, not small slips like these.

## M4 diagnostics: proposition checking (C4) live sample

- `m4_c4_sample_plan.py` (offline): picks 18 rows with a misattributed cite that C4 can check, and 10 clean rows. Seeds are 20261217 and 20261218. Output: `reports/m4_c4_sample_plan.json`.
- `m4_c4_sample_run.py` (live, with hard caps on CourtListener requests and Groq calls; no Gemini). It runs a **preflight** before any request:
  - From the cache, it works out what the run still needs: new lookups, uncached opinions and the most Groq calls it could make.
  - It reads the "user" quota from the API Usage endpoint, which doesn't count against that quota, and refuses to start unless the day window covers the requests and the hour window covers the first hour's share.
  - `--dry-run` prints the plan and the quota check, then stops. `--offline` makes no CourtListener or Groq call.
  - Only requests actually sent count against the cap.
  - Groq reports requests left today only on a completion, so the run reads that figure from each judge response. It stops calling Groq if the figure falls below what the run may still need.
- Report: catches one by one, with each row counted once even when it cites the case twice. Also flags on clean cites, with their key terms; shares by stage; calls and tokens; and why cites had no case to check. That last part is C1 coverage, not C4.
- 2026-12-16: a first run started while the day quota was almost used up (122/125). It ended with 48 of 56 cites at "checking limit reached". It is **not a measurement**. Its lookups and the 3 opinions it fetched stay in the cache.

## Dataset notes: labelling errors we found

These citations are labelled clean in LePhantomCite, but they are mistakes in the source brief. Brieflint flags them correctly, so they are **not** counted as false positives (`KNOWN_LABEL_ERRORS` in `m1_clean_breakdown.py`). They should be reported to the dataset authors, as their README asks.

| Split | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train | United States v. Beros, 833 F.2d 445, 460 (3d Cir. 1987) | Wrong first page: Beros is at **833 F.2d 455**. At 833 F.2d 445 CourtListener has Diggs v. Owens. | Citation Lookup, 2026-12-15: `833 F.2d 445` → Charles Diggs v. David Owens (1987-11-06); `833 F.2d 455` → The United States v. James Beros, Titus McCue … Appeal of James M. Beros |

Also worth reporting, but not scored as errors:
- `2020 WL 1391973` (an amicus brief) and `2016 WL 7667935` (an F.R.B. agency order) are listed in `citations_in_segment` but aren't case citations.
- "FRB Interpretive Letter, 1996 WL 473986 (Dec. 20, 2016)": the year doesn't match its own WL number.
