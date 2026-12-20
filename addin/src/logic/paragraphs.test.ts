import { describe, expect, it } from "vitest";
import { footnoteId, paragraphRef, toRequestParagraphs, totalChars } from "./paragraphs";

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
      expect(texts[paragraphRef(p.id)!.body]).toBe(p.text);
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

describe("footnotes (D40)", () => {
  const texts = [
    "Varghese v. China S. Airlines, 925 F.3d 1339 (11th Cir. 2019).1",
    "",
    "Second body paragraph.2 And a third mark.3",
    "Last paragraph, no notes.",
  ];
  const footnotes = [
    [["Id. at 1345.", "Second paragraph of note 1."]],
    undefined,
    [["See Miller, 174 F.3d 366."], ["", "Supra note 1."]],
  ];

  it("puts each footnote's paragraphs right after the body paragraph holding its mark", () => {
    const paragraphs = toRequestParagraphs(texts, footnotes);
    expect(paragraphs.map((p) => [p.id, p.location])).toEqual([
      ["0", "body"],
      ["fn0.0.0", "footnote"],
      ["fn0.0.1", "footnote"],
      ["2", "body"],
      ["fn2.0.0", "footnote"],
      ["fn2.1.1", "footnote"],
      ["3", "body"],
    ]);
  });

  it("maps every id back to the text it was read from", () => {
    for (const p of toRequestParagraphs(texts, footnotes)) {
      const ref = paragraphRef(p.id)!;
      const text = ref.footnote
        ? footnotes[ref.body]![ref.footnote.note][ref.footnote.paragraph]
        : texts[ref.body];
      expect(text).toBe(p.text);
    }
  });

  it("sends footnotes even when the paragraph holding the mark has no other text", () => {
    const paragraphs = toRequestParagraphs(["", "  "], [undefined, [["Id."]]]);
    expect(paragraphs).toEqual([{ id: "fn1.0.0", text: "Id.", location: "footnote" }]);
  });
});

describe("paragraphRef", () => {
  it("parses body and footnote ids and rejects others", () => {
    expect(paragraphRef("12")).toEqual({ body: 12 });
    expect(paragraphRef(footnoteId(3, 1, 0))).toEqual({
      body: 3,
      footnote: { note: 1, paragraph: 0 },
    });
    expect(paragraphRef("p12")).toBeNull();
    expect(paragraphRef("")).toBeNull();
    expect(paragraphRef("fn1.2")).toBeNull();
    expect(paragraphRef("fn1.2.3x")).toBeNull();
    expect(paragraphRef("xfn1.2.3")).toBeNull();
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
