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

## License

MIT. See [LICENSE](LICENSE). The LePhantomCite dataset is CC BY 4.0 and is not included in this repo.
