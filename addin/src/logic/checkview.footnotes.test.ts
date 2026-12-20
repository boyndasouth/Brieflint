import { expect, it } from "vitest";
import { footnoteNotice } from "./checkview";

it("says when footnotes weren't checked, and why (D40)", () => {
  expect(footnoteNotice("read")).toBeNull();
  expect(footnoteNotice(null)).toBeNull();
  expect(footnoteNotice("unsupported")).toMatch(
    /^Footnotes not checked \(this version of Word can't read them\)/
  );
  expect(footnoteNotice("failed")).toMatch(/^Footnotes not checked/);
});
