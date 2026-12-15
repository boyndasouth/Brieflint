/* global Word */
import type { Paragraph } from "../api/types";
import { toRequestParagraphs } from "../logic/paragraphs";

/**
 * Read every paragraph of the document body in one sync (SPEC §7.1, WordApi 1.1).
 *
 * `body.paragraphs` includes table-cell paragraphs. Ids are the original indexes (see
 * toRequestParagraphs). Word proxies don't outlive their Word.run, so anchoring later re-fetches
 * `body.paragraphs.items[index]` by these ids instead of keeping proxies around.
 */
export async function readParagraphs(): Promise<Paragraph[]> {
  return Word.run(async (context) => {
    const paragraphs = context.document.body.paragraphs;
    paragraphs.load("items/text");
    await context.sync();
    return toRequestParagraphs(paragraphs.items.map((p) => p.text));
  });
}
