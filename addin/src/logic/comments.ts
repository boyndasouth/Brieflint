import type { CitationResult } from "../api/types";
import { VERDICT_LABEL, byDocumentOrder, displayReason } from "./results";

/** D41: comments can't carry tags, so a Brieflint comment is one whose text starts with this. */
export const COMMENT_PREFIX = "Brieflint:";

export function isBrieflintComment(content: string | null | undefined): boolean {
  return typeof content === "string" && content.trimStart().startsWith(COMMENT_PREFIX);
}

/** Cites that get a comment: problems and warnings, in document order. */
export function commentTargets(citations: readonly CitationResult[]): CitationResult[] {
  return citations
    .filter((c) => c.verdict === "problem" || c.verdict === "warning")
    .sort(byDocumentOrder);
}

/** The comment's text: verdict, reason, notes, the CourtListener link, the disclaimer. */
export function commentText(r: CitationResult): string {
  const lines = [`${COMMENT_PREFIX} ${VERDICT_LABEL[r.verdict]}. ${displayReason(r)}`.trim()];
  for (const note of r.notes ?? []) lines.push(note);
  if (r.resolved?.url) lines.push(`Opinion: ${r.resolved.url}`);
  lines.push(
    "Not legal advice. Brieflint is not a citator: it doesn't tell you whether a case is still good law."
  );
  return lines.join("\n");
}

export function addedMessage(added: number, missing: number): string {
  const parts = [`Added ${added} Brieflint comment${added === 1 ? "" : "s"}.`];
  if (missing > 0) {
    parts.push(
      `${missing} citation${missing === 1 ? "" : "s"} couldn't be found in the document, so ${missing === 1 ? "it has" : "they have"} no comment.`
    );
  }
  return parts.join(" ");
}

export function removedMessage(removed: number, kept: number): string {
  if (removed === 0 && kept === 0) return "No Brieflint comments to remove.";
  const parts = [`Removed ${removed} Brieflint comment${removed === 1 ? "" : "s"}.`];
  if (kept > 0) {
    parts.push(
      `Kept ${kept} that ${kept === 1 ? "has" : "have"} replies, so the discussion isn't lost.`
    );
  }
  return parts.join(" ");
}
