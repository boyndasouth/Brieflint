import { describe, expect, it } from "vitest";
import type { CitationResult, Finding, Verdict } from "../api/types";
import {
  diffSide,
  displayReason,
  groupResults,
  keyTermsText,
  NOT_CHECKED_REASON,
  opinionHeading,
  propositionProblems,
  quoteProblems,
  reasonText,
  referenceText,
  STAGE_LABEL,
  summaryLine,
  verifiedPassage,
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

describe("C3 quote findings (M3)", () => {
  const quoteFinding = (status: Finding["status"], summary: string): Finding => ({
    ...finding(status, summary),
    check: "quote",
    quote: {
      brief_text: "a court must always sanction",
      opinion_text: "a court may sanction",
      opinion_type: "lead",
      opinion_author: "",
      notes: [],
      diff: [
        { op: "equal", brief: "a court ", opinion: "a court " },
        { op: "replace", brief: "must always ", opinion: "may " },
        { op: "equal", brief: "sanction", opinion: "sanction" },
      ],
    },
  });

  it("doesn't give a neutral quote note as the reason for a verified cite", () => {
    const r = cite("c1", "verified", [
      finding("pass", "Found on CourtListener: A v. B."),
      { ...finding("unknown", "Quote too short to check reliably."), check: "quote" },
    ]);
    expect(reasonText(r)).toBe("Found on CourtListener: A v. B.");
    const limited = cite("c2", "unverifiable", [
      finding("pass", "Found on CourtListener: A v. B."),
      { ...finding("unknown", "Checking limit reached. Try again later."), check: "quote" },
    ]);
    expect(displayReason(limited)).toBe("Couldn't check: checking limit reached. Try again later.");
  });

  it("lists failing quotes and splits the diff into the two sides", () => {
    const r = cite("c1", "problem", [
      finding("pass", "Found."),
      quoteFinding("fail", "Quote not found in opinion."),
    ]);
    const [q] = quoteProblems(r);
    expect(diffSide(q.quote!.diff, "brief")).toEqual([
      { text: "a court ", changed: false },
      { text: "must always ", changed: true },
      { text: "sanction", changed: false },
    ]);
    expect(diffSide(q.quote!.diff, "opinion").filter((s) => s.changed)).toEqual([
      { text: "may ", changed: true },
    ]);
    expect(diffSide([{ op: "gap", brief: " … ", opinion: " … " }], "brief")).toEqual([
      { text: " … ", changed: false },
    ]);
  });

  it("names the opinion the text comes from", () => {
    expect(opinionHeading("lead", "O'Connor", false)).toBe("In the opinion");
    expect(opinionHeading("combined", "", true)).toBe("Closest text in the opinion");
    expect(opinionHeading("dissent", "Jacobs", false)).toBe("In the dissent (Jacobs)");
  });

  it("adds the over-limit count to the summary line", () => {
    const s = {
      citations: 3,
      verified: 1,
      problems: 0,
      warnings: 0,
      unverifiable: 2,
      not_checked: 0,
      footnotes_checked: false,
    };
    expect(summaryLine({ ...s, quotes_over_limit: 2 })).toBe(
      "3 citations · 1 verified · 0 problems · 0 warnings · 2 couldn't check · 0 not checked · 2 quotes not checked (checking limit)"
    );
    expect(summaryLine(s)).not.toContain("checking limit");
  });
});

describe("C4 proposition findings (M4)", () => {
  const prop = (
    status: Finding["status"],
    verified: boolean,
    extra: Partial<NonNullable<Finding["proposition"]>> = {}
  ): Finding => ({
    check: "proposition",
    status,
    summary: "The case doesn't address this point.",
    evidence: {
      snippet: "the court held the fee claim fails",
      source_url: "https://www.courtlistener.com/opinion/1/a-v-b/",
      verified,
    },
    stage: "llm",
    confidence: 0.6,
    proposition: {
      claim: "A prevailing party may recover fees.",
      passage_text: "the court held the fee claim fails",
      rationale: "The opinion is about something else.",
      label: "not_addressed",
      opinion_type: "lead",
      opinion_author: "",
      key_terms: [
        { term: "prevailing party", hits: 0 },
        { term: "attorney fee", hits: 0 },
      ],
      ...extra,
    },
  });

  it("shows details only on problem or warning cites, and only for unpassed judged findings", () => {
    expect(propositionProblems(cite("c1", "problem", [prop("fail", true)]))).toHaveLength(1);
    expect(propositionProblems(cite("c1", "warning", [prop("unknown", true)]))).toHaveLength(1);
    expect(propositionProblems(cite("c1", "verified", [prop("pass", true)]))).toHaveLength(0);
    expect(propositionProblems(cite("c1", "unverifiable", [prop("unknown", true)]))).toHaveLength(
      0
    );
    expect(
      propositionProblems(cite("c1", "problem", [prop("fail", true, { label: "" })]))
    ).toHaveLength(0);
  });

  it("never shows opinion text that wasn't verified", () => {
    expect(verifiedPassage(prop("fail", true))).toBe("the court held the fee claim fails");
    expect(verifiedPassage(prop("fail", false))).toBe("");
    expect(verifiedPassage(prop("fail", true, { passage_text: "" }))).toBe("");
  });

  it("lists the key terms searched with their hits, and names the stage plainly", () => {
    expect(keyTermsText(prop("fail", true))).toBe("prevailing party (0), attorney fee (0)");
    expect(STAGE_LABEL.llm).toBe("AI review");
    expect(STAGE_LABEL.nli).toBe("Automated comparison");
  });

  it("gives a proposition warning as the reason, but not a neutral proposition note", () => {
    const warn = cite("c1", "warning", [finding("pass", "Found."), prop("unknown", true)]);
    expect(reasonText(warn)).toBe("The case doesn't address this point.");
    const ok = cite("c2", "verified", [finding("pass", "Found."), prop("unknown", true)]);
    expect(reasonText(ok)).toBe("Found.");
  });

  it("adds the proposition over-limit count to the summary line", () => {
    const s = {
      citations: 2,
      verified: 1,
      problems: 0,
      warnings: 0,
      unverifiable: 1,
      not_checked: 0,
      footnotes_checked: false,
    };
    expect(summaryLine({ ...s, propositions_over_limit: 1 })).toBe(
      "2 citations · 1 verified · 0 problems · 0 warnings · 1 couldn't check · 0 not checked · 1 proposition not checked (checking limit)"
    );
  });
});
