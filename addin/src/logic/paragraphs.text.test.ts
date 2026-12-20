import { expect, it } from "vitest";
import { paragraphsFromText } from "./paragraphs";

// Same rule as backend extract.paragraphs_from_text, so playground == CLI for the same text.
it("splits on blank lines like the CLI, keeping each block as is", () => {
  const text = "First line\nsame paragraph.\r\n\r\nSecond.\n  \t\nThird.\n\n\n\n";
  expect(paragraphsFromText(text)).toEqual([
    { id: "p1", text: "First line\nsame paragraph.", location: "body" },
    { id: "p2", text: "Second.", location: "body" },
    { id: "p3", text: "Third.", location: "body" },
  ]);
});

it("returns nothing for blank text", () => {
  expect(paragraphsFromText("")).toEqual([]);
  expect(paragraphsFromText(" \n\n \r\n")).toEqual([]);
});
