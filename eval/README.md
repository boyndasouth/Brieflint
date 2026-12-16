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
- `m4_c4_sample_replay.py` replays the sample from the cache after code changes, with 0 CourtListener requests and the real NLI model.
  - Judge answers come from `data/m4_llm_answers.json` (gitignored). Groq is called only for claims selected with `--live`, under `--max-llm`.
  - A claim whose judge wasn't re-run keeps the live run's outcome and is marked `carried`.
  - From now on, both scripts save every judge answer (label, passage, quote, rationale) in their reports, including answers the pipeline downgrades.

### M4 results: the live sample (2026-12-16)

Run: 36 CourtListener requests (cap 56), 0 × 429, 39 Groq calls (cap 74), 48,863 prompt / 19,558 completion tokens, no Gemini. C4 decisions: NLI 20, judge 39. Report: `reports/m4_c4_sample.json`.

| Misattributed (18 rows) | Count |
|---|---|
| rows caught (problem or warning on the misattributed cite) | **12 / 18** |
| problem | 2 (384 F.2d 314, 168 U.S. 255: judge "not addressed", 2 key terms with 0 hits each) |
| warning | 10 |
| supports (missed) | 2 (4 F.3d 1400, 305 F. Supp. 1364; see below) |
| no case to check: cite matches more than one case (C1) | 4 |
| "couldn't tell what statement this citation supports" | 1 (line 890's first *Spencer* cite, which opens a sentence; its second cite was caught) |

| Clean cites (70) | Count |
|---|---|
| **problem** | **0** |
| warning | 9 |
| supports | 33 |
| unknown: evidence not verifiable | 3 |
| no case to check (C1): matches more than one case 9, short form without its full cite 8, WL/LEXIS 2 | 19 |
| reference cites ("(quoting X)"), no C4 | 5 |
| unknown: no claim | 1 |

**The 9 clean-cite warnings, one by one.** The judge's rationale wasn't saved in the live run. The rationales here come from a re-judge of the same prompts (same passages, temperature 0), with the one exception noted.

| Line, cite | Claim (short) | Signal / ownership | What the judge saw and said | Class |
|---|---|---|---|---|
| 485 `id.` | "The district court did not analyze the language of the sanctions order." | plain / strong | The `Id.` follows "App. 6.", a record cite. eyecite resolved it to BASF, so BASF was checked for a record fact. | **Claim extraction.** Fixed: D20 item 7. Now no C4. |
| 241 174 F.3d 498 | "the two distinct First Amendment violations", from "(contrasting …)" | plain / strong (parenthetical) | A topic, not a proposition. Nothing in *Colson* can "support" it. | **Claim extraction.** Fixed: D27. Now unknown "couldn't tell what statement". |
| 241 135 S.Ct. 346 | The live run checked the wrong sentence ("… a claim for First Amendment retaliation"). "first amendment" had 0 hits. | plain / strong | The cluster and text were right (*Johnson v. City of Shelby*, per curiam, pp. 346–347). No sentence break was seen after *Reed*'s parenthetical, so the real claim sat inside *Reed*'s citation sentence. | **Claim extraction.** Fixed: D20 item 8. Re-judged: **supports**, quoting "In particular, no heightened pleading rule requires plaintiffs seeking damages for violations of constitutional rights to invoke § 1983expressly in order to state a claim." (the missing space is in CourtListener's text). |
| 8 213 Va. 93 | Under Virginia law the invitee's presumption "only applies if the invitee can demonstrate that the business owner had actual, subjective knowledge …" | plain / weak (string cite of 4) | Contradicts, quoting *Tazewell*: "Without knowledge or warning of danger, an invitee may assume that the premises are reasonably safe for his visit." The opinion also states the owner's duty to warn of "latent dangers which were or should have been known to him". | **Plausibly correct: the claim misstates the rule.** Dataset label noise (see Dataset notes). |
| 8 214 Va. 438 and 201 S.E.2d 768 (*La Force*, parallel cites) | Same claim | plain / weak | Not addressed: "They merely describe the general duty owed to invitees" (ordinary care to keep the premises reasonably safe). No actual-knowledge condition. | **Plausibly correct.** Dataset label noise. |
| 288 `Id. at 210` | "After noting that the sentencing enhancement … must be submitted to a jury and found beyond a reasonable doubt, the Court narrowed the issue to 'whether the use of heroin was the actual cause …'" | plain / strong | Not addressed: "No single passage both notes … and also states … Each idea appears in separate passages". *Burrage* says both (the issue in nearly the same words), and both passages were in the top 5. | **Judge too strict** (wants one passage for a two-part claim). |
| 464 574 F.3d 748 | "… when they did so in their Web II proceeding, this Court set it aside as arbitrary and capricious." | plain / strong | Not addressed: the passages say the $500 minimum fee "was vacated as arbitrary, capricious, and unsupported by record evidence", but "do not mention … a Web II proceeding". This opinion *is* the Web II review. | **Judge too strict.** |
| 664 337 F.3d 1179 | "'job restructuring' or assigning existing employees to perform another employee's essential job functions is not a reasonable accommodation." | plain / strong | Live run: not addressed. *Davidson* says "We do not decide whether reassignment is available to a job applicant" and never states the brief's rule. The re-judge **differed**: it said "supports", with a quote whose first piece has 4 words (D26 `ellipsis_short`) and a rationale the opinion doesn't bear out. The claim stays a warning, now through the NLI contradiction hint. | **Plausibly correct** (the brief overstates *Davidson*). |

Not changed here, as instructed: D22 thresholds and the judge prompt (M5, on the split). "Judge too strict" is 2 of 9.

**Misattributed warnings with 0-hit key terms.** For 102 F.2d 147 (negligence), 298 F.3d 307 (second amendment), 324 F. Supp. 223 (freedom of speech) and 91 F. Supp. 129 (discrimination):
- Each has signal plain, strong ownership, and judge label not addressed.
- **What kept each at warning is D22's key-term count:** each claim yields only 1 key term, and D22 needs at least 2 (`MIN_KEY_TERMS`).
- No rule changed.

**The 2 misattributed cites that came back "supports".**
- **4 F.3d 1400 (line 736): a Brieflint claim-extraction error, not dataset noise.**
  - The brief says: "The Supreme Court held that a defendant's silence after being read his Miranda rights cannot be used to impeach his testimony at trial. See United States v. Jerome Susskind (91-1003) James Rumler (91-1004) and Scott Nickerson (91-1005) 4 F.3d 1400 (1993)."
  - The docket numbers cut eyecite's case name short, so the claim became "See United States v. Jerome Susskind (91-1003)".
  - The judge said "supports" ("The opinion explicitly cites United States v. Susskind …"), quoting "United States v. Susskind, 965 F.2d 80 (6th Cir.1992)."
  - The real claim (it is *Doyle v. Ohio*'s rule, and a Sixth Circuit en banc Jencks Act case doesn't hold it) would very likely have been flagged. Proposed fix: D28 (Open).
- **305 F. Supp. 1364 (line 701): plausibly dataset noise.**
  - Claim: "The court ordered the creation of single-member districts to ensure fair and effective representation for racial minorities."
  - Judge: supports, quoting "The Court finds that the only practicable remedy for such unconstitutional deprivation of voting strength is the elimination of the large multi-member house and senate districts in Marion County."
  - The three-judge district court in *Chavis v. Whitcomb* did hold Marion County's multi-member districts unconstitutional and ordered single-member districts. What the brief leaves out is that the Supreme Court reversed (*Whitcomb v. Chavis*, 1971). C4 doesn't check that; it is a citator question.

**The 3 `evidence_unverified` downgrades.**
- The live run's quotes weren't saved. The re-judge produced these:
  - **278 Va. 84** (line 8): the judge quoted the *brief's* quotation ("In the absence of knowledge or warning of danger, …"). That first piece isn't in the opinion; the second piece is. So unverifiable, correctly.
  - **691 F.3d 592** (line 305): the judge joined two non-adjacent sentences into one "continuous" quote. The text matches up to "the court did not abuse its discretion." Then the opinion goes on with "“If the sentencing judge …". The second sentence comes from later in the passage and misspells the name ("Alvaro's" for "Alvarado's"). Unverifiable, correctly.
  - **473 U.S. 479** (line 532): verified this time (supports, quoting *Sedima*'s "(1) conduct (2) of an enterprise (3) through a pattern (4) of racketeering activity").
- **None is a quotation-mark mismatch**, so the approved quotation-mark change was not made. `evidence.py` is unchanged.

**Replay after the fixes (D20 items 7–8, D27).** Report: `reports/m4_c4_sample_replay.json`.
- Cost: 0 CourtListener requests and 11 Groq calls (cap 12), plus 3 identical prompts answered from the new cache (parallel cites).
- Of those calls:
  - 4 re-judged changed claims (135 S.Ct. 346 and the 3 downgrades).
  - 7 recovered rationales for unchanged claims. Only *Davidson* came back with a different verdict.
- 25 claims weren't re-judged and keep the live run's outcome.

| | Before | After |
|---|---|---|
| clean: problem | 0 | 0 |
| clean: warning | 9 | **6** (line 8 ×3, 288, 464, 664) |
| clean: supports | 33 | 33 |
| clean: unknown, no claim | 1 | 3 (174 F.3d 498 and 667 F.3d 555 by D27; 667 F.3d 555 was "supports", a check D27 loses) |
| clean: none, `Id.` of the record | 0 | 1 (485) |
| clean: unknown, evidence not verifiable | 3 | 3 (re-judge noise: 473 U.S. 479 now supports, and its parallel-cite neighbour 677 S.E.2d 272 now unverifiable, from the shared re-judged answer) |
| misattributed rows caught | 12 / 18 | 12 / 18 |

135 S.Ct. 346 moved from warning to **supports**. Fixtures 1–3: claims and verdicts unchanged (`m4_fixture_run.py`).

**Second replay, at M4 close (D27 amendment, D28).** Report: `reports/m4_c4_sample_replay.json` (replaces the first replay's).
- Cost: 0 CourtListener requests and **1 Groq call** (cap 10). 13 prompts were answered from the answer cache. 23 claims weren't re-judged and keep the live run's outcome, as before.
- Only two sample claims change:
  - **667 F.3d 555** (line 305, clean): "(affirming the defendant's sentence because …)" is a claim again under the D27 amendment. NLI decided it (supports, evidence verified), so no judge call.
  - **4 F.3d 1400** (line 736, misattributed): D28 makes the claim "The Supreme Court held that a defendant's silence after being read his Miranda rights cannot be used to impeach his testimony at trial." Re-judged: not addressed, "None of the provided passages discuss Miranda warnings, a defendant's silence, or the use of that silence for impeachment". Result: **warning**. The claim has no key term ("Miranda rights" isn't on the list; "miranda warning" is), so D22's not-addressed rule can't make it a problem.
- On aux_train as a whole: the D27 amendment brings back 43 of 134 dropped parentheticals, none of them a bare topic. D28 changes 11 claims, all of which were cut-off case names before (DECISIONS D27, D28).

| | First replay | Second replay |
|---|---|---|
| clean: problem | 0 | 0 |
| clean: warning | 6 | 6 |
| clean: supports | 33 | **34** (667 F.3d 555) |
| clean: unknown, no claim | 3 | 2 |
| clean: unknown, evidence not verifiable | 3 | 3 |
| misattributed rows caught | 12 / 18 | **13 / 18** (4 F.3d 1400) |
| misattributed: supports (missed) | 2 | 1 (305 F. Supp. 1364, plausibly dataset noise) |

Fixtures 1–3: claims and verdicts unchanged (`m4_fixture_run.py`, only its timings differ). D22 is unchanged. Whether 1 key term with 0 hits should be enough for a problem is an open question for M5 (DECISIONS D22).

## Dataset notes: labelling errors we found

These citations are labelled clean in LePhantomCite, but they are mistakes in the source brief. Brieflint flags them correctly, so they are **not** counted as false positives (`KNOWN_LABEL_ERRORS` in `m1_clean_breakdown.py`). They should be reported to the dataset authors, as their README asks.

| Split | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train | United States v. Beros, 833 F.2d 445, 460 (3d Cir. 1987) | Wrong first page: Beros is at **833 F.2d 455**. At 833 F.2d 445 CourtListener has Diggs v. Owens. | Citation Lookup, 2026-12-15: `833 F.2d 445` → Charles Diggs v. David Owens (1987-11-06); `833 F.2d 455` → The United States v. James Beros, Titus McCue … Appeal of James M. Beros |

M5 tuning split (aux_train). Brieflint's flags here are correct; suspected label errors under the D33 rule:

| Split, line | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train, 171 | DeShaney v. Winnebago Cnty. Dep’t of Soc. Servs., 89 U.S. 189, 199-200 (1989) | Wrong volume: DeShaney is at **489** U.S. 189. At 89 U.S. 189 CourtListener has The Elgee Cotton Cases (1875). | Citation Lookup (cached): `89 U.S. 189` → The Elgee Cotton Cases (1875-05-18) |
| aux_train, 8 | Memco Stores, Inc. v. Yeatman, 232 Va. 50 (1986) | The brief's "quotation" rewords the opinion's sentence (10 word changes, match score 70.8). C3's "Quote not found" is correct. The cached text is clean (`html_with_citations`), so this is not OCR. | Opinion (cluster 1341933): "…to warn the plaintiff of the unsafe condition if it was unknown to her, but was, or should have been, known to the defendant." |

Proposition labels (M4 C4 sample). Brieflint's flags here are correct, so they are not false alarms:

| Split, line | Cited as | Finding | Evidence |
|---|---|---|---|
| aux_train, 8 | Tazewell Supply Co. v. Turner, 213 Va. 93, 189 S.E.2d 347 (1972); Appalachian Power Co. v. La Force, 214 Va. 438, 201 S.E.2d 768 (1974) | The claim says the invitee's presumption applies only if the owner had "actual, subjective knowledge" of the hazard. Neither case says that. The dataset marks only **189 S.E.2d 347** as misattributed: the parallel cite 213 Va. 93 to the same case, and both *La Force* cites, are labelled clean. | *Tazewell* (CourtListener cluster 1224960): "Without knowledge or warning of danger, an invitee may assume that the premises are reasonably safe for his visit", and the owner must warn of "latent dangers which were or should have been known to him". *La Force* (cluster 1278015) states the general duty of ordinary care only. |

Also worth reporting, but not scored as errors:
- `2020 WL 1391973` (an amicus brief) and `2016 WL 7667935` (an F.R.B. agency order) are listed in `citations_in_segment` but aren't case citations.
- "FRB Interpretive Letter, 1996 WL 473986 (Dec. 20, 2016)": the year doesn't match its own WL number.
