import { describe, expect, it } from "vitest";
import { paragraphIndex, toRequestParagraphs, totalChars } from "./paragraphs";

describe("toRequestParagraphs", () => {
  it("keeps original body.paragraphs indexes as ids when blank paragraphs are skipped", () => {
    const texts = [
      "Heading",
      "",
      "Varghese v. China Southern Airlines Co., 925 F.3d 1339 (11th Cir. 2019).",
      "   ",
      "\t",
      "Miller v. United Airlines, Inc., 174 F.3d 366 (2d Cir. 1999).",
      "",
    ];
    const paragraphs = toRequestParagraphs(texts);
    expect(paragraphs.map((p) => p.id)).toEqual(["0", "2", "5"]);
    for (const p of paragraphs) {
      expect(texts[paragraphIndex(p.id)!]).toBe(p.text);
    }
    expect(paragraphs.every((p) => p.location === "body")).toBe(true);
  });

  it("sends text unchanged, non-breaking and double spaces included", () => {
    const text = "Peterson v. Iran Air, 905 F. Supp. 2d 121; Miller, 174 F.3d  366.";
    expect(toRequestParagraphs([text])[0].text).toBe(text);
  });

  it("returns nothing for an empty document", () => {
    expect(toRequestParagraphs([])).toEqual([]);
    expect(toRequestParagraphs(["", " "])).toEqual([]);
  });
});

describe("paragraphIndex", () => {
  it("parses our ids and rejects others", () => {
    expect(paragraphIndex("12")).toBe(12);
    expect(paragraphIndex("p12")).toBeNull();
    expect(paragraphIndex("")).toBeNull();
  });
});

it("totalChars counts every character sent", () => {
  expect(
    totalChars([
      { id: "0", text: "abc" },
      { id: "2", text: "de" },
    ])
  ).toBe(5);
});
