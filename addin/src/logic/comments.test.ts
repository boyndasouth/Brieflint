import { describe, expect, it } from "vitest";
import type { CitationResult, Verdict } from "../api/types";
import {
  addedMessage,
  commentTargets,
  commentText,
  isBrieflintComment,
  removedMessage,
} from "./comments";

function cite(id: string, verdict: Verdict, extra: Partial<CitationResult> = {}): CitationResult {
  return {
    id,
    paragraph_id: "0",
    matched_text: "925 F.3d 1339",
    full_text: "Varghese, 925 F.3d 1339",
    kind: "full",
    resolves_to: null,
    resolved: null,
    verdict,
    findings: [
      {
        check: "existence",
        status: "fail",
        summary: "No case was found for this citation.",
        evidence: null,
        stage: "deterministic",
        confidence: 0,
      },
    ],
    ...extra,
  };
}

describe("comments (D41)", () => {
  it("are found by their prefix only", () => {
    expect(isBrieflintComment("Brieflint: Problem. x")).toBe(true);
    expect(isBrieflintComment("  Brieflint: Warning. x")).toBe(true);
    expect(isBrieflintComment("brieflint: lower case is the user's")).toBe(false);
    expect(isBrieflintComment("See Brieflint: later")).toBe(false);
    expect(isBrieflintComment(null)).toBe(false);
  });

  it("go on problems and warnings only, in document order", () => {
    const list = [
      cite("c10", "warning"),
      cite("c2", "verified"),
      cite("c3", "problem"),
      cite("c4", "unverifiable"),
      cite("c5", "not_checked"),
    ];
    expect(commentTargets(list).map((c) => c.id)).toEqual(["c3", "c10"]);
  });

  it("hold verdict, reason, notes, link and disclaimer, and start with the prefix", () => {
    const text = commentText(
      cite("c1", "problem", {
        notes: ["Proposition couldn't be checked: AI review was busy."],
        resolved: {
          case_name: "Varghese",
          court: "11th Cir.",
          year: 2019,
          url: "https://www.courtlistener.com/opinion/1/x/",
          cluster_id: 1,
        } as unknown as CitationResult["resolved"],
      })
    );
    const lines = text.split("\n");
    expect(isBrieflintComment(text)).toBe(true);
    expect(lines[0]).toMatch(/^Brieflint: Problem\. /);
    expect(text).toContain("Proposition couldn't be checked");
    expect(text).toContain("Opinion: https://www.courtlistener.com/opinion/1/x/");
    expect(lines[lines.length - 1]).toMatch(/^Not legal advice\. Brieflint is not a citator/);
  });

  it("report outcomes in plain English", () => {
    expect(addedMessage(3, 0)).toBe("Added 3 Brieflint comments.");
    expect(addedMessage(1, 1)).toBe(
      "Added 1 Brieflint comment. 1 citation couldn't be found in the document, so it has no comment."
    );
    expect(removedMessage(0, 0)).toBe("No Brieflint comments to remove.");
    expect(removedMessage(2, 1)).toBe(
      "Removed 2 Brieflint comments. Kept 1 that has replies, so the discussion isn't lost."
    );
  });
});
