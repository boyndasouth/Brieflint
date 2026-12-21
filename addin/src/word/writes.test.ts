/* global process */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

// D41: every Brieflint write runs inside withTrackingSuspended. Any file in src/word that
// writes to the document must use the guard, and each exported write function must call it.
const WRITES =
  /insertContentControl\(|insertComment\(|\.delete\((true|false)?\)|highlightColor\s*=/;

it("every module that writes to the document goes through the Track Changes guard", () => {
  const dir = join(process.cwd(), "src/word");
  const writers = readdirSync(dir)
    .filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
    .filter((f) => WRITES.test(readFileSync(join(dir, f), "utf8")));
  expect(writers.sort()).toEqual(["anchor.ts", "comments.ts"]);
  for (const f of writers) {
    const source = readFileSync(join(dir, f), "utf8");
    expect(source).toContain('import { withTrackingSuspended } from "./tracking";');
  }
  const anchor = readFileSync(join(dir, "anchor.ts"), "utf8");
  const comments = readFileSync(join(dir, "comments.ts"), "utf8");
  for (const [source, fn] of [
    [anchor, "anchorCitations"],
    [anchor, "clearAnchors"],
    [comments, "addComments"],
    [comments, "removeBrieflintComments"],
  ] as const) {
    const body = source.slice(source.indexOf(`export async function ${fn}(`));
    const end = body.indexOf("\n}\n");
    expect(body.slice(0, end)).toContain("withTrackingSuspended(");
  }
});
