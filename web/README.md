# web/ — playground

The playground's code lives in [`addin/src/playground/`](../addin/src/playground/) (DECISIONS D42), built as a second webpack entry of the add-in. That way it uses the same result components, API client, lint, type checks and tests as the Word pane.

- Build: `npm run build` in `addin/`. The playground is `dist/index.html`, the root page of the static site.
- Dev: `npm run dev-server` in `addin/`, then open https://localhost:3000/ (the backend must be running on port 8000).
- Text is split into paragraphs on blank lines, the same way as `brieflint check`.
- Limits: 200,000 characters per check, enforced on both the client and the server. There is a privacy toggle (no AI review), and the "not legal advice, not a citator" disclaimer is shown.
- Nothing is stored. Text lives only in the page's memory: not in localStorage, cookies or the URL. `src/playground/nostorage.test.ts` checks this.
