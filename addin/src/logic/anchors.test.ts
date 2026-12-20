import { describe, expect, it } from "vitest";
import type { CitationResult, Verdict } from "../api/types";
import {
  anchorTag,
  anchorTitle,
  highlightFor,
  isBrieflintTag,
  planAnchors,
  restoreValue,
  SEARCH_MAX_CHARS,
  titleWasHighlighted,
} from "./anchors";

function cite(
  id: string,
  paragraphId: string,
  matched: string,
  verdict: Verdict = "problem"
): CitationResult {
  return {
    id,
    paragraph_id: paragraphId,
    matched_text: matched,
    full_text: matched,
    kind: "full",
    resolves_to: null,
    resolved: null,
    verdict,
    findings: [],
  };
}

function hits(plan: ReturnType<typeof planAnchors>): Record<string, [number, string, number]> {
  const out: Record<string, [number, string, number]> = {};
  for (const s of plan.searches)
    for (const c of s.cites) out[c.id] = [s.paragraph.body, s.text, c.hit];
  return out;
}

describe("planAnchors", () => {
  it("searches footnote cites in their footnote paragraph, apart from the body (D40)", () => {
    const paragraphs = new Map([
      ["2", "Miller, 174 F.3d 366 (2d Cir. 1999).1"],
      ["fn2.0.0", "See Miller, 174 F.3d 366; Id. at 370."],
    ]);
    const plan = planAnchors(
      [
        cite("c1", "2", "174 F.3d 366"),
        cite("c2", "fn2.0.0", "174 F.3d 366"),
        cite("c3", "fn2.0.0", "Id. at 370"),
      ],
      paragraphs
    );
    expect(plan.missing).toEqual([]);
    expect(plan.searches).toHaveLength(3);
    const where = Object.fromEntries(
      plan.searches.flatMap((s) => s.cites.map((c) => [c.id, [s.paragraph, c.hit]]))
    );
    expect(where).toEqual({
      c1: [{ body: 2 }, 0],
      c2: [{ body: 2, footnote: { note: 0, paragraph: 0 } }, 0],
      c3: [{ body: 2, footnote: { note: 0, paragraph: 0 } }, 0],
    });
  });

  it("reports a cite in an unknown footnote id as missing, never dropping it", () => {
    const plan = planAnchors(
      [cite("c1", "fn2.0", "174 F.3d 366")],
      new Map([["fn2.0", "174 F.3d 366"]])
    );
    expect(plan).toEqual({ searches: [], missing: ["c1"] });
  });

  it("picks the same cite twice in one paragraph by order of occurrence (one search)", () => {
    const text =
      "Varghese v. China S. Airlines, 925 F.3d 1339 (11th Cir. 2019). See also X. Above all, Varghese, 925 F.3d 1339.";
    const plan = planAnchors(
      [cite("c1", "2", "925 F.3d 1339"), cite("c6", "2", "925 F.3d 1339")],
      new Map([["2", text]])
    );
    expect(plan.missing).toEqual([]);
    expect(plan.searches).toHaveLength(1);
    expect(hits(plan)).toEqual({ c1: [2, "925 F.3d 1339", 0], c6: [2, "925 F.3d 1339", 1] });
  });

  it("uses original paragraph indexes, with gaps from blank paragraphs", () => {
    const paragraphs = new Map([
      ["0", "Heading"],
      ["3", "Miller, 174 F.3d 366 (2d Cir. 1999)."],
      ["7", "Table cell: Miller, 174 F.3d 366 (2d Cir. 1999)"],
    ]);
    const plan = planAnchors(
      [cite("c1", "3", "174 F.3d 366"), cite("c2", "7", "174 F.3d 366")],
      paragraphs
    );
    expect(hits(plan)).toEqual({ c1: [3, "174 F.3d 366", 0], c2: [7, "174 F.3d 366", 0] });
  });

  it("counts occurrences inside a longer cite (Id. inside Id. at 1255)", () => {
    const text = "Zicherman, 516 F.3d 1237. Id. at 1255. Then Id.";
    const plan = planAnchors(
      [cite("c1", "1", "516 F.3d 1237"), cite("c2", "1", "Id. at 1255"), cite("c3", "1", "Id.")],
      new Map([["1", text]])
    );
    // Word's search("Id.") hits "Id." inside "Id. at 1255" first, so c3 is hit 1, not 0.
    expect(hits(plan).c3).toEqual([1, "Id.", 1]);
    expect(hits(plan).c2).toEqual([1, "Id. at 1255", 0]);
  });

  it("keeps raw text: NBSP and double spaces are searched as they are", () => {
    const text = "Peterson, 905 F. Supp. 2d 121; Miller, 174 F.3d  366.";
    const plan = planAnchors(
      [cite("c1", "0", "905 F. Supp. 2d 121"), cite("c2", "0", "174 F.3d  366")],
      new Map([["0", text]])
    );
    expect(plan.missing).toEqual([]);
    expect(hits(plan).c1[1]).toBe("905 F. Supp. 2d 121");
  });

  it("marks cites it can't search for as missing, and still plans the rest", () => {
    const text = "Peterson, 905 F. Supp. 2d 121; Miller, 174 F.3d 366.";
    const long = "9".repeat(SEARCH_MAX_CHARS + 1);
    const plan = planAnchors(
      [
        cite("c1", "0", "905 F. Supp. 2d 121"), // normalized fallback: not in the text as is
        cite("c2", "0", "174 F.3d 366"),
        cite("c3", "0", long),
        cite("c4", "p9", "1 U.S. 1"), // not one of our ids
        cite("c5", "5", "1 U.S. 1"), // paragraph text unknown
        cite("c6", "0", ""),
      ],
      new Map([["0", text]])
    );
    expect(plan.missing.sort()).toEqual(["c1", "c3", "c4", "c5", "c6"]);
    expect(Object.keys(hits(plan))).toEqual(["c2"]);
  });

  it("handles results in any order", () => {
    const text = "A, 1 U.S. 1. B, 1 U.S. 1.";
    const plan = planAnchors(
      [cite("c2", "0", "1 U.S. 1"), cite("c1", "0", "1 U.S. 1")],
      new Map([["0", text]])
    );
    expect(hits(plan)).toEqual({ c1: [0, "1 U.S. 1", 0], c2: [0, "1 U.S. 1", 1] });
  });
});

describe("tags, titles and highlight", () => {
  it("tags are brieflint:<check_id>:<citation_id>", () => {
    expect(anchorTag("chk_1", "c7")).toBe("brieflint:chk_1:c7");
    expect(isBrieflintTag("brieflint:chk_1:c7")).toBe(true);
    expect(isBrieflintTag("user-tag")).toBe(false);
    expect(isBrieflintTag(null)).toBe(false);
  });

  it("highlights only problems and warnings", () => {
    expect(highlightFor("problem")).toBe("Red");
    expect(highlightFor("warning")).toBe("Yellow");
    for (const v of ["unverifiable", "verified", "not_checked"] as const)
      expect(highlightFor(v)).toBeNull();
    expect(titleWasHighlighted(anchorTitle("problem"))).toBe(true);
    expect(titleWasHighlighted(anchorTitle("verified"))).toBe(false);
    expect(titleWasHighlighted("Someone else's control")).toBe(false);
  });

  it("restores the previous highlight; mixed or unknown becomes none", () => {
    expect(restoreValue("#FFFF00")).toBe("#FFFF00");
    expect(restoreValue("")).toBeNull();
    expect(restoreValue(null)).toBeNull();
    expect(restoreValue(undefined)).toBeNull();
  });
});
