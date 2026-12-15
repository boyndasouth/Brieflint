import type { Paragraph } from "../api/types";

/**
 * Build the /checks request from the texts of `body.paragraphs`, in document order (SPEC §7.1).
 *
 * - `body.paragraphs` includes the paragraphs inside table cells (row by row, cell by cell), so
 *   cites in tables are sent and anchored like any other.
 * - The id is the paragraph's ORIGINAL index in `body.paragraphs`, even though empty paragraphs
 *   are skipped, so a result's `paragraph_id` maps straight back to `paragraphs.items[index]`.
 */
export function toRequestParagraphs(texts: readonly string[]): Paragraph[] {
  const out: Paragraph[] = [];
  texts.forEach((text, index) => {
    if (text.trim() !== "") {
      out.push({ id: String(index), text, location: "body" });
    }
  });
  return out;
}

/** The `body.paragraphs` index for a result's paragraph_id, or null if it isn't one of ours. */
export function paragraphIndex(paragraphId: string): number | null {
  return /^\d+$/.test(paragraphId) ? Number(paragraphId) : null;
}

/** Total characters sent, for the client-side size check (the server enforces it too). */
export function totalChars(paragraphs: readonly Paragraph[]): number {
  return paragraphs.reduce((n, p) => n + p.text.length, 0);
}
