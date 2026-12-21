/* global Word, console */
import type { CitationResult, Verdict } from "../api/types";
import {
  anchorTag,
  anchorTitle,
  highlightFor,
  planAnchors,
  restoreValue,
  titleWasHighlighted,
  type SearchPlan,
} from "../logic/anchors";
import type { ParagraphRef } from "../logic/paragraphs";
import type { AnchorState } from "../taskpane/components/ResultItem";
import { brieflintControls, resolveParagraphs } from "./locate";
import { withTrackingSuspended } from "./tracking";

/**
 * Anchoring (SPEC Â§7.2), WordApi 1.1: paragraph.search, Range.insertContentControl,
 * ContentControl tag/title/appearance/font/select/delete. Cites in footnotes (D40) are found
 * through Paragraph.footnotes / NoteItem.body (WordApi 1.5); if Word won't anchor one, it shows
 * as "couldn't find" and is never dropped.
 * Errors are logged by code only, never with document text.
 */

export interface CiteLocation {
  paragraph: ParagraphRef;
  text: string;
  hit: number;
}

export interface AnchorOutcome {
  states: Map<string, AnchorState>;
  /** Where each searchable cite is, for re-finding it if its content control is gone. */
  locations: Map<string, CiteLocation>;
  /** tag -> highlight the cite had before Brieflint highlighted it (problems/warnings only). */
  priors: Map<string, string | null>;
  usedFallback: boolean;
}

// Word.Font docs: "To remove highlight color, set it to null." The typings only allow string.
const NO_HIGHLIGHT = null as unknown as string;

function highlightValue(value: string | null): string {
  return value === null ? NO_HIGHLIGHT : value;
}

function errorCode(e: unknown): string {
  const code = (e as { code?: unknown })?.code;
  return typeof code === "string" ? code : e instanceof Error ? e.name : "unknown";
}

/** Wrap one search hit: hidden content control with our tag; highlight problems and warnings. */
function wrap(
  range: Word.Range,
  checkId: string,
  id: string,
  verdict: Verdict,
  priors: Map<string, string | null>
): void {
  const tag = anchorTag(checkId, id);
  const color = highlightFor(verdict);
  if (color) priors.set(tag, range.font.highlightColor);
  const cc = range.insertContentControl();
  cc.tag = tag;
  cc.title = anchorTitle(verdict);
  cc.appearance = "Hidden";
  if (color) cc.font.highlightColor = color;
}

async function anchorBatch(
  checkId: string,
  searches: SearchPlan[],
  verdicts: Map<string, Verdict>,
  states: Map<string, AnchorState>,
  priors: Map<string, string | null>
): Promise<void> {
  await Word.run(async (context) => {
    const targets = await resolveParagraphs(
      context,
      searches.map((s) => s.paragraph)
    );
    const found = searches.map((s, i) => {
      const paragraph = targets[i];
      if (!paragraph) return null;
      const hits = paragraph.search(s.text, { matchCase: true });
      hits.load("items/font/highlightColor");
      return hits;
    });
    await context.sync();
    // Wrap from the end of the document backwards so earlier hits' ranges stay untouched.
    const jobs: Array<{ range: Word.Range; id: string }> = [];
    searches.forEach((s, i) => {
      for (const c of s.cites) {
        const range = found[i]?.items[c.hit];
        if (range) jobs.push({ range, id: c.id });
        else states.set(c.id, "missing");
      }
    });
    for (const { range, id } of jobs.reverse()) wrap(range, checkId, id, verdicts.get(id)!, priors);
    await context.sync();
    for (const { id } of jobs) states.set(id, "anchored");
  });
}

async function anchorOne(
  checkId: string,
  search: SearchPlan,
  cite: { id: string; hit: number },
  verdict: Verdict,
  priors: Map<string, string | null>
): Promise<boolean> {
  return Word.run(async (context) => {
    const [paragraph] = await resolveParagraphs(context, [search.paragraph]);
    if (!paragraph) return false;
    const hits = paragraph.search(search.text, { matchCase: true });
    hits.load("items/font/highlightColor");
    await context.sync();
    const range = hits.items[cite.hit];
    if (!range) return false;
    wrap(range, checkId, cite.id, verdict, priors);
    await context.sync();
    return true;
  });
}

/**
 * Anchor every citation. Batched in one Word.run; if that fails, remove whatever it left for this
 * check and anchor cites one by one, so one bad cite can't stop the rest.
 */
export async function anchorCitations(
  checkId: string,
  citations: readonly CitationResult[],
  paragraphText: ReadonlyMap<string, string>
): Promise<AnchorOutcome> {
  // One mark batch (batched try plus one-by-one fallback) with Track Changes off (D41).
  return withTrackingSuspended(() => anchorUnwrapped(checkId, citations, paragraphText));
}

async function anchorUnwrapped(
  checkId: string,
  citations: readonly CitationResult[],
  paragraphText: ReadonlyMap<string, string>
): Promise<AnchorOutcome> {
  const plan = planAnchors(citations, paragraphText);
  const verdicts = new Map(citations.map((c) => [c.id, c.verdict]));
  const states = new Map<string, AnchorState>();
  const priors = new Map<string, string | null>();
  for (const id of plan.missing) states.set(id, "missing");
  const locations = new Map<string, CiteLocation>();
  for (const s of plan.searches) {
    for (const c of s.cites) {
      locations.set(c.id, { paragraph: s.paragraph, text: s.text, hit: c.hit });
    }
  }

  try {
    await anchorBatch(checkId, plan.searches, verdicts, states, priors);
    return { states, locations, priors, usedFallback: false };
  } catch (e) {
    console.warn(`Brieflint: batched anchoring failed (${errorCode(e)}); anchoring one by one`);
  }

  // Fallback. Undo a partial batch first (restoring any highlight it recorded).
  try {
    await clearUnwrapped(priors, checkId);
  } catch (e) {
    console.warn(`Brieflint: cleanup before fallback failed (${errorCode(e)})`);
  }
  priors.clear();
  for (const search of plan.searches) {
    for (const cite of search.cites) {
      try {
        const ok = await anchorOne(checkId, search, cite, verdicts.get(cite.id)!, priors);
        states.set(cite.id, ok ? "anchored" : "missing");
      } catch (e) {
        console.warn(`Brieflint: could not anchor ${cite.id} (${errorCode(e)})`);
        states.set(cite.id, "missing");
      }
    }
  }
  return { states, locations, priors, usedFallback: true };
}

/**
 * Remove Brieflint content controls (all of them, or one check's) without touching the text:
 * `delete(true)` keeps the contents. Highlight goes back to what it was before Brieflint set it;
 * if that's unknown (pane reloaded), highlight Brieflint added is removed and any other
 * highlight is left alone. Returns how many controls were removed.
 */
export async function clearAnchors(
  priors: ReadonlyMap<string, string | null>,
  onlyCheckId?: string
): Promise<number> {
  // One Clear batch with Track Changes off (D41): clearing with tracking on would leave
  // formatting revisions whose rejection brings highlights back without their markers.
  return withTrackingSuspended(() => clearUnwrapped(priors, onlyCheckId));
}

// Not wrapped: callers already hold the tracking guard (batches never nest).
function clearUnwrapped(
  priors: ReadonlyMap<string, string | null>,
  onlyCheckId?: string
): Promise<number> {
  return Word.run(async (context) => {
    const controls = await brieflintControls(context, "items/tag,items/title");
    const prefix = onlyCheckId ? anchorTag(onlyCheckId, "") : null;
    let removed = 0;
    for (const cc of controls) {
      if (prefix && !cc.tag.startsWith(prefix)) continue;
      if (priors.has(cc.tag))
        cc.font.highlightColor = highlightValue(restoreValue(priors.get(cc.tag)));
      else if (titleWasHighlighted(cc.title)) cc.font.highlightColor = NO_HIGHLIGHT;
      cc.delete(true);
      removed += 1;
    }
    await context.sync();
    return removed;
  });
}

/**
 * Select a citation in the document: by its content control, else by searching its paragraph
 * again (e.g. the user deleted the control). Returns false if it can't be found.
 */
export async function selectCitation(
  checkId: string,
  citationId: string,
  fallback: CiteLocation | null
): Promise<boolean> {
  return Word.run(async (context) => {
    const tag = anchorTag(checkId, citationId);
    const controls = await brieflintControls(context, "items/tag");
    const control = controls.find((cc) => cc.tag === tag);
    if (control) {
      control.select("Select");
      await context.sync();
      return true;
    }
    if (!fallback) return false;
    const [paragraph] = await resolveParagraphs(context, [fallback.paragraph]);
    if (!paragraph) return false;
    const hits = paragraph.search(fallback.text, { matchCase: true });
    hits.load("items/text");
    await context.sync();
    const range = hits.items[fallback.hit];
    if (!range) return false;
    range.select("Select");
    await context.sync();
    return true;
  });
}

/** Whether the document (body or footnotes) has Brieflint content controls, e.g. from an earlier session. */
export async function hasAnchors(): Promise<boolean> {
  return Word.run(async (context) => {
    return (await brieflintControls(context, "items/tag")).length > 0;
  });
}
