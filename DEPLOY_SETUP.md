# Deploy setup: accounts, tokens and settings (M6 slice 10)

These are one-time steps for the repo owner, on Windows. You create the accounts and tokens yourself; nothing here deploys. Labels in the Hugging Face, Cloudflare and Turso dashboards change from time to time. Where the official docs don't name a button, this guide says so, and you should look for the nearest match.

**Order matters.** Do the steps top to bottom:
1. Hugging Face first. It can stop the plan (see 1.1).
2. Turso, then Cloudflare, then the Space settings, then the GitHub secrets.
3. **Leave the GitHub *variables* (step 7) until Claude asks for the first deploy.** Without them `deploy.yml` skips every job. With them, the next CI pass on `main` deploys.

Keep a scratch text file open (Notepad) for the values you'll paste later. Delete it at the end (step 8).

---

## 1. Hugging Face Space

### 1.1 Check that your plan can host a Docker Space (do this first)
Hugging Face's Spaces docs now say: "Gradio and Docker Spaces run on compute and require a paid plan to create: PRO for personal accounts". The free exception covers only Gradio Spaces on ZeroGPU. Brieflint needs a Docker Space (DECISIONS D4, D43).

1. Sign in at https://huggingface.co.
2. Open https://huggingface.co/spaces and click **Create new Space**.
3. Fill in the form as in 1.2 below, up to **SDK: Docker**.
4. **If Hugging Face asks you to upgrade to PRO, or won't let you pick Docker, stop here and tell Claude.** That changes D4/D43 (host choice or a paid plan), which needs a DECISIONS entry and your approval. Don't upgrade just for this guide.

### 1.2 Create the Space
On the **Create new Space** form:
- **Owner:** your user name.
- **Space name:** `brieflint`. The app's address is then `https://<owner>-brieflint.hf.space`, lower-cased. The docs show the owner and name joined by a hyphen; check the exact address on the Space page after creating it.
- **License:** MIT, the same as the repo.
- **SDK:** **Docker**, blank template, if a template is offered.
- **Hardware:** **CPU basic** (free hardware). If it isn't on the form, change it later under **Settings**.
- **Visibility:** **Public.** A private Space returns 404 to everyone else, so the pane and the playground couldn't reach it. The Space shows only the files `deploy.yml` pushes: `backend/src`, Dockerfile, `pyproject.toml`, `uv.lock`, the Space README. No eval data, fixtures, tests or `.env`. That code is already public on GitHub.

Click **Create Space**. Ignore the "push your code" instructions: `deploy.yml` pushes the code.

Write down:
- `HF_SPACE` = `<owner>/brieflint`
- the app address `https://<owner>-brieflint.hf.space`. In this guide it is **SPACE_URL**.

Free hardware sleeps when unused (the docs give no duration). The pane pings `/health` and shows "Waking the server…" while it starts.

### 1.3 Hugging Face token: write access to this one Space only
1. Click your avatar (top right), then **Settings**, then **Access Tokens**.
2. Click **Create new token** (the docs call it **New token**).
3. **Token type: Fine-grained.**
4. **Name:** `brieflint-deploy-github`.
5. Leave every user-level and org-level permission **unchecked**.
6. Under the repository permissions section, search for and add **`<owner>/brieflint`** (the Space). Give it **write** access to its contents: the docs' permission is `repo.write`, which includes read. Add no other repos.
7. Create the token and copy it into your scratch file as `HF_TOKEN`. It is shown once.
8. Back on the Access Tokens list, open the token and check it lists only `<owner>/brieflint`, with write.

- **It can:** push commits to that one Space repo, which rebuilds and restarts it. It can read that Space's files.
- **It can't:**
  - touch your other models, datasets or Spaces;
  - change your account or billing;
  - read your Space's secrets (secret values can't be read back from Settings at all);
  - act for any organization.
- **Expiry:** Hugging Face has no expiry date for tokens. The docs say a token "that hasn't been used for a year" expires automatically, with an email 30 days before. Every deploy uses it, so in practice it lasts until you delete it.
- **Rotation:** to rotate, create a new one, replace the GitHub secret, then delete the old token.

---

## 2. Production database (Turso): separate from the eval cache

Production gets its **own** database (D43). The eval cache stays as it is. The Space never gets the eval database's URL or token, and your machine refuses to open the production one from the CLI or eval harness (step 2.3).

### 2.1 Create the database
**Dashboard (no install):**
1. Sign in at https://app.turso.tech.
2. Create a new database named **`brieflint-prod`**. The docs don't document the dashboard steps; look for **Create Database**.
3. Pick the location nearest the Space. Hugging Face doesn't say where Spaces run; a US East location is a reasonable default.
4. Open the database and copy its URL (`libsql://…`) into your scratch file as **PROD_DB_URL**.

**Or the CLI.** On Windows the Turso CLI needs WSL (Turso's install docs). In a WSL terminal:
```
turso db create brieflint-prod
turso db show brieflint-prod          # copy the URL line (libsql://...)
```

Check that PROD_DB_URL is **different** from `TURSO_DATABASE_URL` in your local `.env`, which is the eval cache.

### 2.2 Production database token: this one database, read-write, with an expiry
**Dashboard:**
1. On `brieflint-prod`, create a token. The docs don't document the dashboard steps; look for **Create Token**.
2. Choose **read and write** access. The server writes the opinion cache and the Groq day count.
3. Set an expiration if the dashboard offers one.

**CLI (WSL):**
```
turso db tokens create brieflint-prod --expiration 90d
```

Copy the token into your scratch file as **PROD_DB_TOKEN**.

- **It can:** read and write `brieflint-prod` only. Per Turso's docs, a database token "can be used to connect to one database".
- **It can't:** reach the eval cache or any other database; create or delete databases; manage your Turso account.
- **Expiry:** 90 days with the command above. Without `--expiration`, Turso's default token "never expires".
  - When it expires, the Space can't open its cache and will most likely fail to start. The pane then says it can't reach the server.
  - Put a reminder in your calendar for day 80. To renew: create a new token, replace the Space secret `TURSO_AUTH_TOKEN` (step 5), and the Space restarts by itself.

### 2.3 Lock your machine out of the production database
Add this line to your local `C:\Users\shiwi\Brieflint\.env` (not `.env.example`):
```
BRIEFLINT_PROD_DB_URL=<PROD_DB_URL>
```
From then on, `brieflint check`, the eval harness and every script refuse to open that URL (D43; tested in `backend/tests/test_prod_db_guard.py`). Don't put the production *token* in `.env`.

---

## 3. Groq key for the Space (recommended: a separate key)
1. Sign in at https://console.groq.com and open **API Keys**.
2. Create a key named `brieflint-space`. The docs weren't checked for this step; look for **Create API Key**.
3. Copy it into your scratch file as **GROQ_KEY_SPACE**.

- **Why separate:** you can revoke the Space's key without breaking your local runs. Groq keys aren't scoped: any key can use the whole account's models and **shares the account's rate limits**. That's why the server caps itself at 80 judge calls a day (`GROQ_PUBLIC_DAILY_CAP`, D39).
- **Expiry:** none that Brieflint relies on. Revoke it in the console to stop it.

## 4. CourtListener token
The Space uses **your existing CourtListener API token** (copy it from your local `.env`, `COURTLISTENER_TOKEN`). As far as this guide knows, CourtListener gives one token per account with no scopes; this wasn't checked in their docs. The server leaves 25 requests a day untouched for you (`CL_OWNER_RESERVE`, D39) and re-reads CourtListener's own usage count every minute, so your local work keeps some headroom.

---

## 5. Cloudflare Pages

### 5.1 Account ID
In the Cloudflare dashboard (https://dash.cloudflare.com), press **Ctrl+K**, type **Copy account ID** and select it. Or open **Workers & Pages** and copy **Account ID** under **Account Details**. Put it in your scratch file as **CF_ACCOUNT_ID**.

### 5.2 API token: Pages Edit on your account only
1. Click the profile icon (top right), then **Settings** (or **My Profile**), then **API Tokens**. Click **Create Token**.
2. Under **Custom token**, click **Get started**.
3. **Token name:** `brieflint-pages-deploy`.
4. **Permissions:** one row: **Account** → **Cloudflare Pages** → **Edit**. No other rows, and no Zone permissions.
5. **Account Resources:** **Include** → *your account* (not "All accounts").
6. **Client IP Address Filtering:** leave empty. GitHub's runners use changing IPs.
7. **Token expiration** (or TTL): **90 days** (choices are No expiration, 7, 30, 90 days, 1 year, Custom). Add a calendar reminder for day 80.
8. **Continue to summary**, check it reads "Cloudflare Pages: Edit" on your account only, then **Create Token**. Copy it into your scratch file as **CF_TOKEN**. It is shown once.

- **It can:** create, deploy to and delete Pages projects and deployments in this one account. Pages is the static site: add-in files, manifest, playground.
- **It can't:**
  - change DNS, domains, Workers, R2, other accounts, billing or users;
  - read any of your other Cloudflare data;
  - do anything to Hugging Face, Turso or GitHub.
- **Expiry:** what you picked in step 7. When it expires, Pages deploys fail in GitHub Actions, but the live site stays up. Renew by creating a new token and replacing the GitHub secret.

### 5.3 Create the Pages project (with the token, no browser login)
Pages projects made by direct upload can't set their production branch in the dashboard, so create the project with Wrangler. Open **PowerShell**:
```powershell
cd C:\Users\shiwi\Brieflint\addin
$env:CLOUDFLARE_API_TOKEN = "<CF_TOKEN>"
$env:CLOUDFLARE_ACCOUNT_ID = "<CF_ACCOUNT_ID>"
npx --yes wrangler@4 pages project create brieflint --production-branch=main
```
Then **close this PowerShell window**, so the token doesn't stay in its environment.

Find the site address:
1. In the dashboard, open **Workers & Pages** → **brieflint**.
2. The address is `https://<label>.pages.dev`. Cloudflare's docs: "your project name plus a few random characters if your project name is already taken".
3. Put the label (the part before `.pages.dev`) in your scratch file as **PAGES_LABEL**. Usually it's `brieflint`.

---

## 6. Hugging Face Space: secrets and variables
Open the Space → **Settings** → **Variables and secrets**.

**Secrets** (private; can't be read back once set; not copied if someone duplicates the Space):

| Name | Value | Why |
|---|---|---|
| `COURTLISTENER_TOKEN` | your CourtListener token | case lookups and opinion text |
| `GROQ_API_KEY` | GROQ_KEY_SPACE | AI review of propositions (C4). Never used in privacy mode |
| `TURSO_DATABASE_URL` | PROD_DB_URL | the production cache and Groq day counts. **Not** the eval cache URL |
| `TURSO_AUTH_TOKEN` | PROD_DB_TOKEN | access to the production database only |

**Variables.** These are **public**: anyone can see them on the Space page, and Docker gets them as build args. Use them only for non-secret settings:

| Name | Value | Why |
|---|---|---|
| `CORS_ORIGINS` | `https://<PAGES_LABEL>.pages.dev` | the only browser origin allowed to call the API in production. Leave `localhost` out: local development uses your own backend |
| `PAGES_SUBDOMAIN` | `<PAGES_LABEL>` | also allows this site's PR previews (`https://pr-<n>.<PAGES_LABEL>.pages.dev`), with an anchored match (D43) |

Everything else uses the code defaults, which match `.env.example`:
- 10 checks per IP per hour;
- CourtListener limits of 5 a minute, 50 an hour and 125 a day, with 25 a day reserved for you;
- Groq capped at 80 calls a day;
- Gemini fallback off;
- client IP taken from the rightmost `X-Forwarded-For` entry.

If you want a different reserve or cap without making the number public, add it as a **secret** (`CL_OWNER_RESERVE`, `GROQ_PUBLIC_DAILY_CAP`), not as a variable. `/v1/budget` never shows them.

**Don't add** to the Space:
- `GEMINI_API_KEY`;
- the eval `TURSO_*` values;
- `BRIEFLINT_PROD_DB_URL` (that's for your machine only);
- `HF_TOKEN` (the model is built into the image).

---

## 7. GitHub repository settings
Go to https://github.com/boyndasouth/Brieflint → **Settings** → **Secrets and variables** → **Actions**.

### 7.1 Secrets: add these now
**Secrets** tab → **New repository secret** for each:

| Name | Value | Used by |
|---|---|---|
| `HF_TOKEN` | HF_TOKEN from 1.3 | the `space` job, to push to the Space |
| `CLOUDFLARE_API_TOKEN` | CF_TOKEN from 5.2 | the `pages` job (`wrangler pages deploy`) |
| `CLOUDFLARE_ACCOUNT_ID` | CF_ACCOUNT_ID from 5.1 | the `pages` job. Not really secret, but kept with the token |

GitHub doesn't pass secrets to workflows triggered by forks, and `deploy.yml` also refuses fork PRs outright.

### 7.2 Variables: wait until Claude asks for the first deploy
**Variables** tab → **New repository variable**. **Setting these arms the deploy**: the next CI pass on `main` deploys the Space and the site, and each same-repo PR gets a preview.

| Name | Value | Why |
|---|---|---|
| `HF_SPACE` | `<owner>/brieflint` | which Space the `space` job pushes to |
| `CF_PAGES_PROJECT` | `brieflint` | the project `wrangler pages deploy` targets |
| `CF_PAGES_SUBDOMAIN` | `<PAGES_LABEL>` (only if it differs from `brieflint`) | the site address for the manifest and previews |
| `BRIEFLINT_API_BASE` | `<SPACE_URL>/v1` | baked into the add-in and the playground, so they call the Space. Public anyway |

**What the Pages build gets:** only `BRIEFLINT_API_BASE` and the site's own address. Both are public URLs. No CourtListener, Groq or Turso value ever reaches GitHub Actions or the static site. Those live only in the Space's secrets (step 6), where the running backend reads them.

---

## 8. Clean up and confirm
- Delete the scratch text file (and empty the Recycle Bin).
- Your local `.env` now has `BRIEFLINT_PROD_DB_URL` (step 2.3) and still has the **eval** `TURSO_*` values. Nothing else changed.
- Nothing above deploys. The first deploy happens only after:
  1. you report your MANUAL_CHECK §5 pass (desktop + web);
  2. Claude asks, and you add the step 7.2 variables;
  3. a push to `main` passes CI.

### Where each value lives (summary)

| Value | GitHub secret | GitHub variable | Space secret | Space variable | Your `.env` |
|---|---|---|---|---|---|
| HF token (Space write) | `HF_TOKEN` | | | | |
| Cloudflare token (Pages Edit) | `CLOUDFLARE_API_TOKEN` | | | | |
| Cloudflare account ID | `CLOUDFLARE_ACCOUNT_ID` | | | | |
| Space id / Pages project / label / API base | | `HF_SPACE`, `CF_PAGES_PROJECT`, `CF_PAGES_SUBDOMAIN`, `BRIEFLINT_API_BASE` | | | |
| CourtListener token | | | `COURTLISTENER_TOKEN` | | (already there, for local use) |
| Groq key | | | `GROQ_API_KEY` (Space key) | | (your own key) |
| Production DB URL | | | `TURSO_DATABASE_URL` | | `BRIEFLINT_PROD_DB_URL` (guard only) |
| Production DB token | | | `TURSO_AUTH_TOKEN` | | never |
| Eval cache URL / token | | | never | | `TURSO_*` (unchanged) |
| Allowed origins | | | | `CORS_ORIGINS`, `PAGES_SUBDOMAIN` | |
