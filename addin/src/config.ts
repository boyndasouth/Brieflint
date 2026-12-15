// Build-time settings (webpack DefinePlugin; see webpack.config.js). Guarded with `typeof` so the
// module also loads under vitest, where DefinePlugin doesn't run.
declare const __BRIEFLINT_API_BASE__: string | undefined;
declare const __BRIEFLINT_WAKE_TIMEOUT_MS__: number | undefined;

/** API base URL. In dev it's "/api/v1" on the pane's own origin, proxied to the backend. */
export const API_BASE: string =
  typeof __BRIEFLINT_API_BASE__ === "string" ? __BRIEFLINT_API_BASE__ : "/api/v1";

/** How long to keep pinging /health on open before showing an error (cold starts can be slow). */
export const WAKE_TIMEOUT_MS: number =
  typeof __BRIEFLINT_WAKE_TIMEOUT_MS__ === "number" ? __BRIEFLINT_WAKE_TIMEOUT_MS__ : 120_000;
