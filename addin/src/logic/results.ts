import type { CheckSummary, CitationResult, Verdict } from "../api/types";

export interface VerdictGroup {
  verdict: Verdict;
  title: string;
  items: CitationResult[];
}

/** Display order and headings (most urgent first). */
export const VERDICT_GROUPS: ReadonlyArray<{ verdict: Verdict; title: string }> = [
  { verdict: "problem", title: "Problems" },
  { verdict: "warning", title: "Warnings" },
  { verdict: "unverifiable", title: "Couldn't check" },
  { verdict: "verified", title: "Verified" },
  { verdict: "not_checked", title: "Not checked" },
];

/** Short label for a verdict chip. */
export const VERDICT_LABEL: Record<Verdict, string> = {
  problem: "Problem",
  warning: "Warning",
  unverifiable: "Couldn't check",
  verified: "Verified",
  not_checked: "Not checked",
};

export const NOT_CHECKED_REASON = "Statutes, rules and secondary sources aren't checked.";
export const NOT_ANCHORED = "Couldn't find this citation in the document.";

/** "c12" -> 12: citation ids are numbered in document order. */
export function citeNumber(id: string): number {
  const n = Number(id.replace(/^\D+/, ""));
  return Number.isFinite(n) ? n : Number.MAX_SAFE_INTEGER;
}

export function byDocumentOrder(a: CitationResult, b: CitationResult): number {
  return citeNumber(a.id) - citeNumber(b.id);
}

/** Non-empty groups in VERDICT_GROUPS order, each in document order. */
export function groupResults(citations: readonly CitationResult[]): VerdictGroup[] {
  return VERDICT_GROUPS.map(({ verdict, title }) => ({
    verdict,
    title,
    items: citations.filter((c) => c.verdict === verdict).sort(byDocumentOrder),
  })).filter((g) => g.items.length > 0);
}

/**
 * The one-line reason, the same text the CLI prints (cli._reason): the first failing finding,
 * else the first unknown one, else the first pass. The CLI's "Refers to c3." prefix is shown
 * separately in the pane (referenceText), with the cite instead of an internal id.
 */
export function reasonText(r: CitationResult): string {
  if (r.verdict === "not_checked") return NOT_CHECKED_REASON;
  for (const status of ["fail", "unknown", "pass"] as const) {
    const finding = r.findings.find((f) => f.status === status);
    if (finding) return finding.summary;
  }
  return "";
}

/** What the pane shows as the reason: unverifiable reads "Couldn't check: <reason>". */
export function displayReason(r: CitationResult): string {
  const reason = reasonText(r);
  if (r.verdict === "unverifiable") {
    return reason ? `Couldn't check: ${lowerFirst(reason)}` : "Couldn't check this citation.";
  }
  return reason;
}

/** For short cites, Id. and supra: "Refers to <full cite>". */
export function referenceText(
  r: CitationResult,
  byId: ReadonlyMap<string, CitationResult>
): string | null {
  if (!r.resolves_to) return null;
  const target = byId.get(r.resolves_to);
  return target ? `Refers to ${target.full_text || target.matched_text}` : null;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "16 citations · 0 verified · 12 problems · 1 warning · 3 couldn't check · 0 not checked" */
export function summaryLine(s: CheckSummary): string {
  return [
    plural(s.citations, "citation", "citations"),
    `${s.verified} verified`,
    plural(s.problems, "problem", "problems"),
    plural(s.warnings, "warning", "warnings"),
    `${s.unverifiable} couldn't check`,
    `${s.not_checked} not checked`,
  ].join(" · ");
}

function lowerFirst(s: string): string {
  // Keep proper nouns and acronyms ("CourtListener", "Westlaw/Lexis"): only lower a capital
  // that starts an ordinary word followed by a lowercase letter, and not a known name.
  if (/^(CourtListener|Westlaw|Lexis|Brieflint)\b/.test(s)) return s;
  return /^[A-Z][a-z]/.test(s) ? s[0].toLowerCase() + s.slice(1) : s;
}
