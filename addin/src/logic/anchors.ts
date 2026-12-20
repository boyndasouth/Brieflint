import type { CitationResult, Verdict } from "../api/types";
import { byDocumentOrder } from "./results";
import { paragraphRef, type ParagraphRef } from "./paragraphs";

/** Word's search() rejects strings longer than this. */
export const SEARCH_MAX_CHARS = 255;
export const TAG_PREFIX = "brieflint:";

/** Content control tag (SPEC §7.2): brieflint:<check_id>:<citation_id>. */
export function anchorTag(checkId: string, citationId: string): string {
  return `${TAG_PREFIX}${checkId}:${citationId}`;
}

export function isBrieflintTag(tag: string | null | undefined): boolean {
  return typeof tag === "string" && tag.startsWith(TAG_PREFIX);
}

/** Content control title; also records whether Brieflint highlighted it (see clear). */
export function anchorTitle(verdict: Verdict): string {
  return `Brieflint: ${verdict}`;
}

export function titleWasHighlighted(title: string | null | undefined): boolean {
  return title === anchorTitle("problem") || title === anchorTitle("warning");
}

/** Word highlight colour by verdict (SPEC §7.2: problem red-ish, warning yellow). */
export function highlightFor(verdict: Verdict): "Red" | "Yellow" | null {
  if (verdict === "problem") return "Red";
  if (verdict === "warning") return "Yellow";
  return null;
}

/**
 * Highlight to put back on Clear. Word reads "" for mixed highlight, which can't be set back,
 * so it becomes null (none). Unknown (e.g. after a pane reload): null.
 */
export function restoreValue(prior: string | null | undefined): string | null {
  return prior ? prior : null;
}

/** One `paragraph.search(text)` and which of its hits belongs to which citation. */
export interface SearchPlan {
  /** The body or footnote paragraph to search in (D40). */
  paragraph: ParagraphRef;
  text: string;
  cites: Array<{ id: string; hit: number }>;
}

export interface AnchorPlan {
  searches: SearchPlan[];
  /** Citations that can't be searched for (no text, too long, not in the paragraph text). */
  missing: string[];
}

/** Start offsets of non-overlapping occurrences, scanning left to right like Word's search. */
function occurrences(haystack: string, needle: string): number[] {
  const out: number[] = [];
  for (let i = haystack.indexOf(needle); i >= 0; i = haystack.indexOf(needle, i + needle.length)) {
    out.push(i);
  }
  return out;
}

/**
 * Decide which search hit anchors each citation (SPEC §7.2: by order of occurrence).
 *
 * Citation ids are in document order, so within a paragraph each citation is found at or after
 * the end of the previous one; its hit index is the number of occurrences of the same text that
 * start before it. That also handles a cite whose text occurs inside another cite (e.g. "Id."
 * inside "Id. at 1255"), where plain "k-th cite gets k-th hit" would pick the wrong range.
 *
 * `paragraphText` maps paragraph ids to the exact text sent to /checks.
 */
export function planAnchors(
  citations: readonly CitationResult[],
  paragraphText: ReadonlyMap<string, string>
): AnchorPlan {
  const byParagraph = new Map<string, CitationResult[]>();
  for (const c of citations) {
    const list = byParagraph.get(c.paragraph_id) ?? [];
    list.push(c);
    byParagraph.set(c.paragraph_id, list);
  }

  const searches = new Map<string, SearchPlan>();
  const missing: string[] = [];
  for (const [paragraphId, cites] of byParagraph) {
    const ref = paragraphRef(paragraphId);
    const text = paragraphText.get(paragraphId);
    let cursor = 0;
    for (const c of [...cites].sort(byDocumentOrder)) {
      const needle = c.matched_text;
      if (ref === null || text === undefined || !needle || needle.length > SEARCH_MAX_CHARS) {
        missing.push(c.id);
        continue;
      }
      const at = text.indexOf(needle, cursor);
      if (at < 0) {
        missing.push(c.id); // e.g. normalized fallback text that isn't in the document as is
        continue;
      }
      const hit = occurrences(text, needle).filter((o) => o < at).length;
      cursor = at + needle.length;
      const key = `${paragraphId}\u0000${needle}`;
      const plan = searches.get(key) ?? { paragraph: ref, text: needle, cites: [] };
      plan.cites.push({ id: c.id, hit });
      searches.set(key, plan);
    }
  }
  return { searches: [...searches.values()], missing };
}
