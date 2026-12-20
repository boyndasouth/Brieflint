import type { Paragraph } from "../api/types";

/**
 * Where a request paragraph lives in Word, so a result's `paragraph_id` maps back to it.
 *
 * - Body: `body.paragraphs.items[body]`.
 * - Footnote (D40): `body.paragraphs.items[body].footnotes.items[note].body.paragraphs.items[paragraph]`,
 *   i.e. the `note`-th footnote whose reference mark is in body paragraph `body`.
 */
export interface ParagraphRef {
  body: number;
  footnote?: { note: number; paragraph: number };
}

/**
 * Footnote texts per body paragraph: `footnotes[b][k][j]` is the text of paragraph j of the k-th
 * footnote referenced from body paragraph b. Missing entries mean "no footnotes there".
 */
export type FootnoteTexts = ReadonlyArray<ReadonlyArray<readonly string[]> | undefined>;

export function footnoteId(body: number, note: number, paragraph: number): string {
  return `fn${body}.${note}.${paragraph}`;
}

/**
 * Build the /checks request in document order (SPEC §7.1, §7.3, D40).
 *
 * - `body.paragraphs` includes the paragraphs inside table cells (row by row, cell by cell), so
 *   cites in tables are sent and anchored like any other.
 * - A body paragraph's id is its ORIGINAL index in `body.paragraphs`, even though empty
 *   paragraphs are skipped, so a result's `paragraph_id` maps straight back to it.
 * - Footnote paragraphs come right after the body paragraph holding their reference mark (even
 *   if that paragraph's own text is blank), so `Id.` and *supra* in a footnote resolve against
 *   the cites before it in reading order. Their ids are `fn<body>.<note>.<paragraph>`.
 */
export function toRequestParagraphs(
  texts: readonly string[],
  footnotes: FootnoteTexts = []
): Paragraph[] {
  const out: Paragraph[] = [];
  texts.forEach((text, index) => {
    if (text.trim() !== "") {
      out.push({ id: String(index), text, location: "body" });
    }
    (footnotes[index] ?? []).forEach((note, k) => {
      note.forEach((noteText, j) => {
        if (noteText.trim() !== "") {
          out.push({ id: footnoteId(index, k, j), text: noteText, location: "footnote" });
        }
      });
    });
  });
  return out;
}

const BODY_ID = /^\d+$/;
const FOOTNOTE_ID = /^fn(\d+)\.(\d+)\.(\d+)$/;

/** Where a result's paragraph_id points in Word, or null if it isn't one of ours. */
export function paragraphRef(paragraphId: string): ParagraphRef | null {
  if (BODY_ID.test(paragraphId)) return { body: Number(paragraphId) };
  const m = FOOTNOTE_ID.exec(paragraphId);
  if (!m) return null;
  return { body: Number(m[1]), footnote: { note: Number(m[2]), paragraph: Number(m[3]) } };
}

/** Total characters sent, for the client-side size check (the server enforces it too). */
export function totalChars(paragraphs: readonly Paragraph[]): number {
  return paragraphs.reduce((n, p) => n + p.text.length, 0);
}

/**
 * Split pasted text into paragraphs the way the CLI does (extract.paragraphs_from_text): on blank
 * lines, ids p1..pn, blocks kept as they are. So the playground and `brieflint check` get the same
 * results for the same text.
 */
export function paragraphsFromText(text: string): Paragraph[] {
  return text
    .replace(/\r\n/g, "\n")
    .split(/\n\s*\n/)
    .filter((block) => block.trim() !== "")
    .map((block, i) => ({ id: `p${i + 1}`, text: block, location: "body" as const }));
}
