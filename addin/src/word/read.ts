/* global Word, console */
import type { Paragraph } from "../api/types";
import type { FootnoteStatus } from "../logic/checkview";
import { toRequestParagraphs } from "../logic/paragraphs";
import { canReadFootnotes } from "./requirements";

export interface ReadResult {
  paragraphs: Paragraph[];
  /** Whether footnotes were read (D40): never skipped silently. */
  footnotes: FootnoteStatus;
}

function errorCode(e: unknown): string {
  const code = (e as { code?: unknown })?.code;
  return typeof code === "string" ? code : e instanceof Error ? e.name : "unknown";
}

/**
 * Body paragraphs only, in one sync (SPEC §7.1, WordApi 1.1).
 *
 * `body.paragraphs` includes table-cell paragraphs. Ids are the original indexes (see
 * toRequestParagraphs). Word proxies don't outlive their Word.run, so anchoring later finds the
 * paragraphs again by these ids instead of keeping proxies around.
 */
async function readBody(): Promise<Paragraph[]> {
  return Word.run(async (context) => {
    const paragraphs = context.document.body.paragraphs;
    paragraphs.load("items/text");
    await context.sync();
    return toRequestParagraphs(paragraphs.items.map((p) => p.text));
  });
}

/**
 * Body paragraphs and, after each, the footnotes whose reference marks it holds (D40, WordApi
 * 1.5: Paragraph.footnotes, NoteItem.body). Three syncs whatever the document's size.
 */
async function readWithFootnotes(): Promise<Paragraph[]> {
  return Word.run(async (context) => {
    const paragraphs = context.document.body.paragraphs;
    paragraphs.load("items/text");
    await context.sync();
    const notes = paragraphs.items.map((p) => {
      const collection = p.footnotes;
      collection.load("items/type");
      return collection;
    });
    await context.sync();
    const bodies = notes.map((collection) =>
      collection.items.map((note) => {
        const ps = note.body.paragraphs;
        ps.load("items/text");
        return ps;
      })
    );
    await context.sync();
    return toRequestParagraphs(
      paragraphs.items.map((p) => p.text),
      bodies.map((perNote) => perNote.map((ps) => ps.items.map((p) => p.text)))
    );
  });
}

/** Read the document for /checks. If footnotes can't be read, the body still is, and the pane says so. */
export async function readDocument(): Promise<ReadResult> {
  if (!canReadFootnotes()) return { paragraphs: await readBody(), footnotes: "unsupported" };
  try {
    return { paragraphs: await readWithFootnotes(), footnotes: "read" };
  } catch (e) {
    console.warn(`Brieflint: couldn't read footnotes (${errorCode(e)}); checking the body only`);
    return { paragraphs: await readBody(), footnotes: "failed" };
  }
}
