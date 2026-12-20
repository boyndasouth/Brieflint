import * as React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  FluentProvider,
  RendererProvider,
  createDOMRenderer,
  webDarkTheme,
  webLightTheme,
} from "@fluentui/react-components";
import type { CheckResponse, CitationResult, Finding, Verdict } from "../../api/types";
import ResultsList from "./ResultsList";
import type { AnchorState } from "./ResultItem";

function f(status: Finding["status"], summary: string): Finding {
  return {
    check: "existence",
    status,
    summary,
    evidence: null,
    stage: "deterministic",
    confidence: 0,
  };
}

function cite(id: string, verdict: Verdict, findings: Finding[], full: string): CitationResult {
  return {
    id,
    paragraph_id: "2",
    matched_text: full,
    full_text: full,
    kind: "full",
    resolves_to: null,
    resolved: null,
    verdict,
    findings,
  };
}

const response: CheckResponse = {
  check_id: "chk_test",
  citation_count: 4,
  citations: [
    cite(
      "c4",
      "unverifiable",
      [f("unknown", "CourtListener doesn't index Westlaw/Lexis numbers.")],
      "Martinez, 2019 WL 4639462"
    ),
    cite("c1", "problem", [f("fail", "No case at 925 F.3d 1339.")], "Varghese, 925 F.3d 1339"),
    cite(
      "c2",
      "warning",
      [f("unknown", "Not found on CourtListener.")],
      "Shaboon, 2013 IL App (1st) 111279-U"
    ),
    cite("c3", "verified", [f("pass", "Found: Muhammad v. Walmart.")], "Muhammad, 732 F.3d 104"),
  ],
  summary: {
    citations: 4,
    verified: 1,
    problems: 1,
    warnings: 1,
    unverifiable: 1,
    not_checked: 0,
    footnotes_checked: false,
  },
  budget: null,
  progress: null,
};

function render(theme: typeof webLightTheme, anchors: Map<string, AnchorState>): string {
  return renderToStaticMarkup(
    <RendererProvider renderer={createDOMRenderer()}>
      <FluentProvider theme={theme}>
        <ResultsList
          response={response}
          anchors={anchors}
          selectedId="c1"
          onSelect={() => undefined}
        />
      </FluentProvider>
    </RendererProvider>
  );
}

describe("ResultsList", () => {
  it("renders the summary, groups in order, reasons and Couldn't check", () => {
    const html = render(webLightTheme, new Map([["c4", "missing"]]));
    expect(html).toContain(
      "4 citations · 1 verified · 1 problem · 1 warning · 1 couldn&#x27;t check · 0 not checked"
    );
    const order = ["Problems (1)", "Warnings (1)", "Couldn&#x27;t check (1)", "Verified (1)"].map(
      (h) => html.indexOf(h)
    );
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(html).toContain("No case at 925 F.3d 1339.");
    expect(html).toContain(
      "Couldn&#x27;t check: CourtListener doesn&#x27;t index Westlaw/Lexis numbers."
    );
    expect(html).toContain("Couldn&#x27;t find this citation in the document.");
    expect(html).toContain('aria-current="true"');
  });

  it("shows a warning's reason and the check that couldn't run as a note (D35)", () => {
    const warned: CitationResult = {
      ...cite("c9", "warning", [f("fail", "Quote differs from the opinion.")], "Smith, 925 F.3d 1339"),
      notes: ["Proposition couldn't be checked: Undecided."],
    };
    const html = renderToStaticMarkup(
      <RendererProvider renderer={createDOMRenderer()}>
        <FluentProvider theme={webLightTheme}>
          <ResultsList
            response={{ ...response, citations: [warned] }}
            anchors={new Map()}
            selectedId={null}
            onSelect={() => undefined}
          />
        </FluentProvider>
      </RendererProvider>
    );
    expect(html).toContain("Quote differs from the opinion.");
    expect(html).toContain("Proposition couldn&#x27;t be checked: Undecided.");
  });

  it("renders in the dark theme too", () => {
    expect(render(webDarkTheme, new Map())).toContain("Problems (1)");
  });
});

describe("ResultsList quote diff (M3)", () => {
  const quote: Finding = {
    check: "quote",
    status: "fail",
    summary: "Quote not found in opinion.",
    evidence: {
      snippet: "incorrect legal statements are not sanctionable",
      source_url: "https://www.courtlistener.com/opinion/783938/storey/",
      verified: true,
    },
    stage: "deterministic",
    confidence: 0.7,
    quote: {
      brief_text: "Incorrect legal statements are sanctionable",
      opinion_text: "incorrect legal statements are not sanctionable",
      opinion_type: "combined",
      opinion_author: "Sotomayor",
      notes: [],
      diff: [
        {
          op: "equal",
          brief: "Incorrect legal statements are ",
          opinion: "incorrect legal statements are ",
        },
        { op: "insert", brief: "", opinion: "not " },
        { op: "equal", brief: "sanctionable", opinion: "sanctionable" },
      ],
    },
  };
  const withQuote: CheckResponse = {
    ...response,
    citations: [
      cite(
        "c5",
        "problem",
        [f("pass", "Found on CourtListener: Storey."), quote],
        "Storey, 347 F.3d 370"
      ),
    ],
  };

  function renderQuote(theme: typeof webLightTheme): string {
    return renderToStaticMarkup(
      <RendererProvider renderer={createDOMRenderer()}>
        <FluentProvider theme={theme}>
          <ResultsList
            response={withQuote}
            anchors={new Map()}
            selectedId={null}
            onSelect={() => undefined}
          />
        </FluentProvider>
      </RendererProvider>
    );
  }

  it("shows the brief's quote, the opinion text with the changed words marked, and a link", () => {
    const html = renderQuote(webLightTheme);
    expect(html).toContain("Quote not found in opinion.");
    expect(html).toContain("In your brief");
    expect(html).toContain("Closest text in the opinion");
    expect(html).toMatch(/<ins[^>]*>not<\/ins> sanctionable/);
    expect(html).toContain("Struck-through words are in your brief but not the opinion");
    expect(html).toContain('href="https://www.courtlistener.com/opinion/783938/storey/"');
    expect(html).toContain("Open opinion on CourtListener");
  });

  it("treats the weak-ownership message as not found too (D17)", () => {
    const weak = { ...quote, summary: "Quote not found in opinion. It may not be from this case." };
    const html = renderToStaticMarkup(
      <RendererProvider renderer={createDOMRenderer()}>
        <FluentProvider theme={webLightTheme}>
          <ResultsList
            response={{
              ...withQuote,
              citations: [cite("c5", "warning", [weak], "Storey, 347 F.3d 370")],
            }}
            anchors={new Map()}
            selectedId={null}
            onSelect={() => undefined}
          />
        </FluentProvider>
      </RendererProvider>
    );
    expect(html).toContain("It may not be from this case.");
    expect(html).toContain("Closest text in the opinion");
  });

  it("renders the quote diff in the dark theme too", () => {
    expect(renderQuote(webDarkTheme)).toContain("In your brief");
  });
});

describe("ResultsList proposition details (M4)", () => {
  const prop = (verified: boolean): Finding => ({
    check: "proposition",
    status: "fail",
    summary: "The case doesn't address this point, and its key terms appear nowhere in it.",
    evidence: {
      snippet: verified ? "Searched the whole opinion for: prevailing party. None found." : "",
      source_url: "https://www.courtlistener.com/opinion/2/fishoff/",
      verified,
    },
    stage: "llm",
    confidence: 0.7,
    proposition: {
      claim: "A prevailing party may recover fees.",
      passage_text: "",
      rationale: "The opinion concerns a jury instruction.",
      label: "not_addressed",
      opinion_type: "lead",
      opinion_author: "",
      key_terms: [{ term: "prevailing party", hits: 0 }],
    },
  });

  function renderProp(theme: typeof webLightTheme, finding: Finding): string {
    return renderToStaticMarkup(
      <RendererProvider renderer={createDOMRenderer()}>
        <FluentProvider theme={theme}>
          <ResultsList
            response={{
              ...response,
              citations: [
                cite("c7", "problem", [f("pass", "Found."), finding], "Fishoff, 1 F.3d 1"),
              ],
            }}
            anchors={new Map()}
            selectedId={null}
            onSelect={() => undefined}
          />
        </FluentProvider>
      </RendererProvider>
    );
  }

  it("shows the claim, the terms searched, why, the stage and a link", () => {
    const html = renderProp(webLightTheme, prop(true));
    expect(html).toContain("Your brief says");
    expect(html).toContain("A prevailing party may recover fees.");
    expect(html).toContain("Searched the whole opinion for: prevailing party (0)");
    expect(html).toContain("Why: The opinion concerns a jury instruction.");
    expect(html).toContain("Decided by: AI review");
    expect(html).toContain('href="https://www.courtlistener.com/opinion/2/fishoff/"');
  });

  it("shows a verified supporting passage, and never an unverified one", () => {
    const withPassage = (verified: boolean): Finding => {
      const p = prop(verified);
      return {
        ...p,
        evidence: { ...p.evidence!, snippet: "fees are not recoverable here" },
        proposition: { ...p.proposition!, passage_text: "fees are not recoverable here" },
      };
    };
    expect(renderProp(webLightTheme, withPassage(true))).toContain("fees are not recoverable here");
    expect(renderProp(webDarkTheme, withPassage(false))).not.toContain(
      "fees are not recoverable here"
    );
  });
});
