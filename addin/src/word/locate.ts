/* global Word */
import type { ParagraphRef } from "../logic/paragraphs";
import { isBrieflintTag } from "../logic/anchors";
import { canReadFootnotes } from "./requirements";

/**
 * Word proxies don't outlive their Word.run, so paragraphs are found again from their refs.
 * Body refs take one sync; footnote refs (WordApi 1.5) two more, whatever their number.
 * An entry is undefined if the paragraph is gone (the document changed since it was read).
 */
export async function resolveParagraphs(
  context: Word.RequestContext,
  refs: readonly ParagraphRef[]
): Promise<Array<Word.Paragraph | undefined>> {
  const paragraphs = context.document.body.paragraphs;
  paragraphs.load("items/style"); // any light property: we only need the item proxies
  await context.sync();
  const out = refs.map((r) => (r.footnote ? undefined : paragraphs.items[r.body]));
  if (!refs.some((r) => r.footnote)) return out;

  const notes = new Map<number, Word.NoteItemCollection>();
  for (const r of refs) {
    const paragraph = paragraphs.items[r.body];
    if (!r.footnote || !paragraph || notes.has(r.body)) continue;
    const collection = paragraph.footnotes;
    collection.load("items/type");
    notes.set(r.body, collection);
  }
  await context.sync();

  const bodies = new Map<string, Word.ParagraphCollection>();
  for (const r of refs) {
    if (!r.footnote) continue;
    const key = `${r.body}.${r.footnote.note}`;
    const note = notes.get(r.body)?.items[r.footnote.note];
    if (!note || bodies.has(key)) continue;
    const collection = note.body.paragraphs;
    collection.load("items/style");
    bodies.set(key, collection);
  }
  await context.sync();
  refs.forEach((r, i) => {
    if (r.footnote) {
      out[i] = bodies.get(`${r.body}.${r.footnote.note}`)?.items[r.footnote.paragraph];
    }
  });
  return out;
}

/**
 * Brieflint's content controls: the body's, plus each footnote body's when Word can read
 * footnotes. Deduplicated by tag (each cite is anchored once), so a control is never handled
 * twice even if Word also lists footnote controls under the main body. `properties` must
 * include items/tag.
 */
export async function brieflintControls(
  context: Word.RequestContext,
  properties: string
): Promise<Word.ContentControl[]> {
  const collections: Word.ContentControlCollection[] = [];
  const main = context.document.body.contentControls;
  main.load(properties);
  collections.push(main);
  let notes: Word.NoteItemCollection | null = null;
  if (canReadFootnotes()) {
    notes = context.document.body.footnotes;
    notes.load("items/type");
  }
  await context.sync();
  if (notes && notes.items.length > 0) {
    for (const note of notes.items) {
      const controls = note.body.contentControls;
      controls.load(properties);
      collections.push(controls);
    }
    await context.sync();
  }
  const seen = new Set<string>();
  const out: Word.ContentControl[] = [];
  for (const cc of collections.flatMap((c) => c.items)) {
    if (!isBrieflintTag(cc.tag) || seen.has(cc.tag)) continue;
    seen.add(cc.tag);
    out.push(cc);
  }
  return out;
}
