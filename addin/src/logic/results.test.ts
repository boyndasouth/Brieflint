import { describe, expect, it } from "vitest";
import type { CitationResult, Finding, Verdict } from "../api/types";
import {
  displayReason,
  groupResults,
  NOT_CHECKED_REASON,
  reasonText,
  referenceText,
  summaryLine,
} from "./results";

function finding(status: Finding["status"], summary: string): Finding {
  return {
    check: "existence",
    status,
    summary,
    evidence: null,
    stage: "deterministic",
    confidence: 0,
  };
}

function cite(
  id: string,
  verdict: Verdict,
  findings: Finding[] = [],
  extra: Partial<CitationResult> = {}
): CitationResult {
  return {
    id,
    paragraph_id: "0",
    matched_text: `${id} F.3d 1`,
    full_text: `Case ${id}, ${id} F.3d 1 (2019)`,
    kind: "full",
    resolves_to: null,
    resolved: null,
    verdict,
    findings,
    ...extra,
  };
}

describe("groupResults", () => {
  it("orders groups problem, warning, unverifiable, verified, not checked; items in document order", () => {
    const groups = groupResults([
      cite("c10", "verified"),
      cite("c2", "not_checked"),
      cite("c9", "problem"),
      cite("c3", "unverifiable"),
      cite("c1", "problem"),
      cite("c4", "warning"),
    ]);
    expect(groups.map((g) => g.verdict)).toEqual([
      "problem",
      "warning",
      "unverifiable",
      "verified",
      "not_checked",
    ]);
    expect(groups[0].items.map((c) => c.id)).toEqual(["c1", "c9"]);
    expect(groups[2].title).toBe("Couldn't check");
  });

  it("drops empty groups", () => {
    expect(groupResults([cite("c1", "verified")]).map((g) => g.verdict)).toEqual(["verified"]);
    expect(groupResults([])).toEqual([]);
  });
});

describe("reasonText (same rule as cli._reason)", () => {
  it("prefers fail, then unknown, then pass", () => {
    const r = cite("c1", "problem", [
      finding("pass", "Found."),
      finding("unknown", "Hmm."),
      finding("fail", "No case at 925 F.3d 1339."),
    ]);
    expect(reasonText(r)).toBe("No case at 925 F.3d 1339.");
    expect(
      reasonText(cite("c2", "warning", [finding("pass", "Found."), finding("unknown", "Hmm.")]))
    ).toBe("Hmm.");
    expect(reasonText(cite("c3", "verified", [finding("pass", "Found.")]))).toBe("Found.");
  });

  it("explains not-checked citations", () => {
    expect(reasonText(cite("c1", "not_checked"))).toBe(NOT_CHECKED_REASON);
  });
});

describe("displayReason", () => {
  it("prefixes unverifiable with Couldn't check", () => {
    const short = cite("c4", "unverifiable", [
      finding("unknown", "Couldn't tell which earlier citation this short form refers to."),
    ]);
    expect(displayReason(short)).toBe(
      "Couldn't check: couldn't tell which earlier citation this short form refers to."
    );
  });

  it("keeps proper nouns capitalised", () => {
    const wl = cite("c5", "unverifiable", [
      finding(
        "unknown",
        "CourtListener doesn't index Westlaw/Lexis numbers. Check this citation in Westlaw or Lexis."
      ),
    ]);
    expect(displayReason(wl)).toBe(
      "Couldn't check: CourtListener doesn't index Westlaw/Lexis numbers. Check this citation in Westlaw or Lexis."
    );
  });

  it("leaves other verdicts' reasons as they are", () => {
    expect(
      displayReason(cite("c1", "problem", [finding("fail", "No case at 925 F.3d 1339.")]))
    ).toBe("No case at 925 F.3d 1339.");
  });
});

it("referenceText names the full cite a short form points to", () => {
  const full = cite("c1", "problem");
  const id = cite("c2", "problem", [], { kind: "id", resolves_to: "c1", matched_text: "Id." });
  const byId = new Map([full, id].map((c) => [c.id, c]));
  expect(referenceText(id, byId)).toBe("Refers to Case c1, c1 F.3d 1 (2019)");
  expect(referenceText(full, byId)).toBeNull();
});

it("summaryLine counts every verdict", () => {
  expect(
    summaryLine({
      citations: 16,
      verified: 0,
      problems: 12,
      warnings: 1,
      unverifiable: 3,
      not_checked: 0,
      footnotes_checked: false,
    })
  ).toBe("16 citations · 0 verified · 12 problems · 1 warning · 3 couldn't check · 0 not checked");
  expect(
    summaryLine({
      citations: 1,
      verified: 1,
      problems: 0,
      warnings: 0,
      unverifiable: 0,
      not_checked: 0,
      footnotes_checked: false,
    })
  ).toBe("1 citation · 1 verified · 0 problems · 0 warnings · 0 couldn't check · 0 not checked");
});
