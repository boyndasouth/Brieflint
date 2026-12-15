# Brieflint

A Microsoft Word add-in that checks the legal citations in a brief **before it is filed**:

- does the case exist?
- do the name, court and year match?
- does the quoted language actually appear in the opinion?
- does the opinion support the point it is cited for?

Every finding comes with evidence from the source opinion.

> **Not legal advice. Not a citator.** Brieflint helps you review citations. It does not tell you whether a case is still good law, and it can be wrong. Always read the cases you cite.

**Status:** early development. M1 (backend core and `brieflint check` CLI) is done; the Word add-in starts at M2. See [SPEC.md](SPEC.md) for the plan and [DECISIONS.md](DECISIONS.md) for departures from it.

## What it does not do

- **It is not a citator.** It does not say whether a case is still good law, because there is no negative-treatment data on the free tier.
- **Statutes, regulations and law reviews** are detected and listed as "not checked". They are not verified.
- **Non-US law** is not supported.
- **No AppSource / Marketplace listing.** You install it by sideloading, or from a public manifest URL.
- **No user accounts or sign-in.**
- **No legal advice.**
- **Westlaw and Lexis numbers** (e.g. `2019 WL 4639462`) can't be confirmed. CourtListener doesn't index them, so these citations are marked "unverifiable" and you should check them in Westlaw or Lexis.
- **Coverage gaps:** "not found on CourtListener" counts as a problem only in U.S. Reports and the federal reporters (F., F.2d–F.4th, F. Supp.–F. Supp. 3d). Elsewhere (state, regional and specialty reporters) it is only a warning, because CourtListener's coverage there is incomplete.

### Stretch goals (not in v1)

- Pin-cite checking (C5).
- A case-name search fallback for Westlaw/Lexis citations. It would spend the scarce CourtListener request budget, so it isn't built yet.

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

### Add-in behaviour and known limits (M2)

- **Check document** reads every body paragraph, including table cells, and sends them to the backend. The pane lists results by verdict, problems first. A citation Brieflint couldn't check reads "Couldn't check: <reason>". That isn't a finding against the citation.
- **Marking the document:** each found citation is wrapped in a hidden content control tagged `brieflint:<check_id>:<citation_id>`. Problems are highlighted red and warnings yellow. Clicking a result selects its citation. If the citation can't be found, the result says "Couldn't find this citation in the document".
- **Clear highlights** removes Brieflint's content controls (keeping the text) and puts back the highlight each citation had before. Two exceptions:
  - After the pane is reloaded, it can only remove Brieflint's red or yellow highlight. It leaves other highlighting alone.
  - A citation that had several highlight colours gets none.
- **Not in M2:** footnotes and Word comments (M6). The pane uses WordApi 1.1 only, and its footer shows which requirement sets the host supports. Track Changes behaviour is being checked (see `fixtures/word/MANUAL_CHECK.md`).

## License

MIT. See [LICENSE](LICENSE). The LePhantomCite dataset is CC BY 4.0 and is not included in this repo.
