/* global Word, console */
import type { CitationResult } from "../api/types";
import { anchorTag } from "../logic/anchors";
import { commentTargets, commentText } from "../logic/comments";
import type { CiteLocation } from "./anchor";
import { brieflintComments, brieflintControls, resolveParagraphs } from "./locate";
import { withTrackingSuspended } from "./tracking";

/**
 * Word comments (D41, WordApi 1.4: Range.insertComment, Body.getComments, Comment.delete,
 * Comment.replies). Each add or remove is one write batch with Track Changes suspended.
 * Errors are logged by code only, never with document text.
 */

function errorCode(e: unknown): string {
  const code = (e as { code?: unknown })?.code;
  return typeof code === "string" ? code : e instanceof Error ? e.name : "unknown";
}

/** Where to put a cite's comment: its content control if it still has one, else a fresh search. */
async function commentRanges(
  context: Word.RequestContext,
  checkId: string,
  targets: readonly CitationResult[],
  locations: ReadonlyMap<string, CiteLocation>
): Promise<Array<Word.Range | undefined>> {
  const controls = await brieflintControls(context, "items/tag");
  const byTag = new Map(controls.map((cc) => [cc.tag, cc]));
  const ranges: Array<Word.Range | undefined> = targets.map((t) =>
    byTag.get(anchorTag(checkId, t.id))?.getRange("Whole")
  );
  const fallback = targets
    .map((t, i) => ({ i, where: locations.get(t.id) }))
    .filter((x) => ranges[x.i] === undefined && x.where !== undefined);
  if (fallback.length === 0) return ranges;
  const paragraphs = await resolveParagraphs(
    context,
    fallback.map((x) => x.where!.paragraph)
  );
  const hits = fallback.map((x, k) => {
    const found = paragraphs[k]?.search(x.where!.text, { matchCase: true });
    found?.load("items/text");
    return found;
  });
  await context.sync();
  fallback.forEach((x, k) => {
    ranges[x.i] = hits[k]?.items[x.where!.hit];
  });
  return ranges;
}

/** Comment on one cite in its own Word.run (the one-by-one fallback). */
function commentOne(
  checkId: string,
  t: CitationResult,
  locations: ReadonlyMap<string, CiteLocation>
): Promise<boolean> {
  return Word.run(async (context) => {
    const [range] = await commentRanges(context, checkId, [t], locations);
    if (!range) return false;
    range.insertComment(commentText(t));
    await context.sync();
    return true;
  });
}

/** Number of Brieflint comments in the document (to offer Replace or Cancel). */
export async function countBrieflintComments(): Promise<number> {
  return Word.run(async (context) => (await brieflintComments(context)).length);
}

/**
 * One comment per problem or warning, anchored on the cite. Batched; if the batch fails, cites
 * are commented one by one so one bad cite can't stop the rest. Returns how many were added
 * and how many cites couldn't be found.
 */
export async function addComments(
  checkId: string,
  citations: readonly CitationResult[],
  locations: ReadonlyMap<string, CiteLocation>
): Promise<{ added: number; missing: number }> {
  const targets = commentTargets(citations);
  if (targets.length === 0) return { added: 0, missing: 0 };
  return withTrackingSuspended(async () => {
    try {
      return await Word.run(async (context) => {
        const ranges = await commentRanges(context, checkId, targets, locations);
        let added = 0;
        targets.forEach((t, i) => {
          const range = ranges[i];
          if (!range) return;
          range.insertComment(commentText(t));
          added += 1;
        });
        await context.sync();
        return { added, missing: targets.length - added };
      });
    } catch (e) {
      console.warn(`Brieflint: batched comments failed (${errorCode(e)}); adding one by one`);
    }
    // Word may have applied part of the failed batch. Comments are only added when there were
    // none (or right after Replace removed them), so removing reply-less ones undoes just that.
    try {
      await removeUnwrapped();
    } catch (e) {
      console.warn(`Brieflint: cleanup before one-by-one comments failed (${errorCode(e)})`);
    }
    let added = 0;
    for (const t of targets) {
      try {
        if (await commentOne(checkId, t, locations)) added += 1;
      } catch (e) {
        console.warn(`Brieflint: could not comment on ${t.id} (${errorCode(e)})`);
      }
    }
    return { added, missing: targets.length - added };
  });
}

/** Delete Brieflint comments, keeping any with replies (D41). One tracked-off batch. */
export async function removeBrieflintComments(): Promise<{ removed: number; kept: number }> {
  return withTrackingSuspended(removeUnwrapped);
}

// Not wrapped: callers already hold the tracking guard (batches never nest).
function removeUnwrapped(): Promise<{ removed: number; kept: number }> {
  return Word.run(async (context) => {
    const comments = await brieflintComments(context);
    const replies = comments.map((c) => {
      const r = c.replies;
      r.load("items/id");
      return r;
    });
    await context.sync();
    let removed = 0;
    let kept = 0;
    comments.forEach((c, i) => {
      if (replies[i].items.length > 0) {
        kept += 1;
      } else {
        c.delete();
        removed += 1;
      }
    });
    await context.sync();
    return { removed, kept };
  });
}
