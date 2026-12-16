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
- **Many clean citations can't be checked from an excerpt.** On the tuning split, 84 of 456 clean citations could be checked. Most of the rest (321) are short cites such as "*Id.* at 5" or "925 F.3d at 1345" whose full citation was cut off when the brief was split into excerpts. In a whole brief the full citation is usually present.

<!-- m5-results:start -->
## Benchmark results (LePhantomCite, held-out `eval` split)

The held-out run hasn't happened yet (DECISIONS D29–D30). This section is
generated by `eval/report.py` from `eval/reports/`; it fills in after the run.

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
