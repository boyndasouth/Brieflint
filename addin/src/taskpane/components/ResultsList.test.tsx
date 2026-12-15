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
  budget_degraded: false,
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

  it("renders in the dark theme too", () => {
    expect(render(webDarkTheme, new Map())).toContain("Problems (1)");
  });
});
