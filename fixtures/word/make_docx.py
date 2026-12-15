"""Build the Word fixtures and their plain-text twins from one spec.

    uv run --project backend --with python-docx python fixtures/word/make_docx.py [1 2 3]

Writes fixtures/word/fixture1_mata.docx, fixture2_clean.docx and fixture3_altered.docx, plus
backend/tests/fixtures/mata_excerpt_word.txt, clean_excerpt_word.txt and
altered_excerpt_word.txt (pass fixture numbers to rebuild only some; default all).
Each twin has the same text as its .docx, one block per Word paragraph (table cells included), so
`brieflint check <twin>.txt` is the CLI reference for the manual Word run.

Every addition to the M1 fixtures repeats a cite that already appears earlier, so CourtListener
sees the same unique cites in the same order and the M1 recordings replay unchanged (offline
tests). The additions exercise Word anchoring:
  - the same cite twice in one paragraph (pick by order of occurrence);
  - cites inside a table;
  - a non-breaking space and a double space inside cites (the D12 raw-slice fix);
  - an empty paragraph (paragraph ids are the original body.paragraphs indexes).

Fixture 3 (M3) is the text of backend/tests/fixtures/altered_excerpt.txt with Word's smart
quotes and apostrophes (what AutoFormat produces as you type), so C3 sees curly quotes.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

HERE = Path(__file__).resolve().parent
TWINS = HERE.parents[1] / "backend" / "tests" / "fixtures"
NBSP = " "


@dataclass
class Para:
    text: str
    heading: bool = False


@dataclass
class Table:
    rows: list[tuple[str, str]]  # first row is the header


Block = Para | Table

FIXTURE_1: list[Block] = [
    Para("Fixture 1: excerpt built on the fake citations in Mata v. Avianca", heading=True),
    Para(""),  # empty paragraph: ids below are original indexes, with a gap here
    Para(
        "Plaintiff respectfully submits that the Montreal Convention's two-year limitation "
        "period was tolled while the bankruptcy stay was in effect. The Eleventh Circuit "
        "squarely so held in Varghese v. China Southern Airlines Co., Ltd., 925 F.3d 1339 "
        "(11th Cir. 2019), and other courts agree. See Shaboon v. Egyptair, 2013 IL App (1st) "
        f"111279-U (Ill. App. Ct. 2013); Peterson v. Iran Air, 905{NBSP}F. Supp. 2d 121 "
        "(D.D.C. 2012); Martinez v. Delta Airlines, Inc., 2019 WL 4639462 (Tex. App. Sept. 25, "
        "2019); Estate of Durden v. KLM Royal Dutch Airlines, 2017 WL 2418825 (Ga. Ct. App. "
        "June 5, 2017). Plaintiff relies above all on Varghese v. China Southern Airlines Co., "
        "Ltd., 925 F.3d 1339 (11th Cir. 2019)."
    ),
    Para(
        "The Second Circuit has reached the same result. Miller v. United Airlines, Inc., "
        "174 F.3d  366, 371-72 (2d Cir. 1999). The tolling rule follows from the purpose of the "
        "automatic stay. Zicherman v. Korean Air Lines Co., Ltd., 516 F.3d 1237, 1254 (11th Cir. "
        "2008). Id. at 1255."
    ),
    Para(
        "The Varghese court relied on several earlier decisions. See Holliday v. Atl. Capital "
        "Corp., 738 F.2d 1153 (11th Cir. 1984); Hyatt v. N. Cent. Airlines, 92 F.3d 1074 (11th "
        "Cir. 1996); Zaunbrecher v. Transocean Offshore Deepwater Drilling, 772 F.3d 1278, 1283 "
        "(11th Cir. 2014); Gen. Wire Spring Co. v. O'Neal Steel, Inc., 556 F.2d 713, 716 (5th "
        "Cir. 1977)."
    ),
    Para("Defendant's motion to dismiss should therefore be denied. Varghese, 925 F.3d at 1345."),
    Para("Table of principal authorities", heading=True),
    Table(
        [
            ("Authority", "Cited for"),
            (
                "Zicherman v. Korean Air Lines Co., Ltd., 516 F.3d 1237 (11th Cir. 2008)",
                "Purpose of the automatic stay",
            ),
            (
                "Holliday v. Atl. Capital Corp., 738 F.2d 1153 (11th Cir. 1984)",
                "Earlier tolling decision",
            ),
        ]
    ),
]

FIXTURE_2: list[Block] = [
    Para("Fixture 2: clean excerpt with real citations", heading=True),
    Para(""),
    Para(
        '"Under Rule 11, a court may sanction an attorney for, among other things, '
        'misrepresenting facts or making frivolous legal arguments." Muhammad v. Walmart Stores '
        f"East, L.P., 732{NBSP}F.3d 104, 108 (2d Cir. 2013) (per curiam). At the same time, "
        '"[m]erely incorrect legal statements are not sanctionable under Rule 11(b)(2)." Storey '
        "v. Cello Holdings, L.L.C., 347 F.3d 370, 391 (2d Cir. 2003)."
    ),
    Para(
        '"The fact that a legal theory is a long-shot does not necessarily mean it is '
        'sanctionable." Fishoff v. Coty Inc., 634 F.3d 647, 654 (2d Cir. 2011). An argument is '
        'frivolous only where it has "no chance of success." Id. Courts have nonetheless '
        "imposed sanctions where existing law plainly foreclosed the claim. See Star Mark Mgmt., "
        "Inc. v. Koon Chun Hing Kee Soy & Sauce Factory, Ltd., 682 F.3d 170, 178 (2d Cir. 2012); "
        "Simon DeBartolo Grp., L.P. v. Richard E. Jacobs Grp., Inc., 186 F.3d 157, 176 (2d Cir. "
        "1999). The long-shot standard governs here. Fishoff v. Coty Inc., 634 F.3d 647, 654 "
        "(2d Cir. 2011)."
    ),
    Para(""),
    Para(
        'Filing papers "without taking the necessary care in their preparation" is an "abuse of '
        'the judicial system." Cooter & Gell v. Hartmarx Corp., 496 U.S.  384, 398 (1990). Rule '
        '11 gives attorneys an "incentive to stop, think and investigate more carefully before '
        'serving and filing papers." Cooter & Gell, 496 U.S. at 398. The court may also act '
        "under 28 U.S.C. § 1927 and its inherent power. See Chambers v. NASCO, Inc., 501 U.S. "
        "32, 44-45 (1991)."
    ),
    Para(
        "Forging a judge's signature is a federal crime. 18 U.S.C. § 505. That statute \"is "
        'concerned . . . with protecting the integrity of a government function." United States '
        "v. Reich, 479 F.3d 179, 188 (2d Cir. 2007)."
    ),
    Para("Table of principal authorities", heading=True),
    Table(
        [
            ("Authority", "Cited for"),
            ("Chambers v. NASCO, Inc., 501 U.S. 32 (1991)", "Inherent power to sanction"),
            ("United States v. Reich, 479 F.3d 179 (2d Cir. 2007)", "Forging a judge's signature"),
        ]
    ),
]


def smart_quotes(text: str) -> str:
    """Straight quotes -> curly, as Word's AutoFormat does: an opening mark after a space or an
    opening bracket (or at the start), a closing mark otherwise; apostrophes become ’."""
    text = re.sub(r'(^|[\s(\[])"', "\\1\u201c", text)
    return text.replace('"', "\u201d").replace("'", "\u2019")


def fixture_3() -> list[Block]:
    source = TWINS / "altered_excerpt.txt"
    paras = [b for b in re.split(r"\n\s*\n", source.read_text(encoding="utf-8")) if b.strip()]
    blocks: list[Block] = [
        Para("Fixture 3: real citations, one altered quote, one misattributed proposition", True),
        Para(""),
    ]
    blocks += [Para(smart_quotes(b.strip())) for b in paras]
    return blocks


def write_docx(blocks: list[Block], path: Path) -> None:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    for block in blocks:
        if isinstance(block, Table):
            table = doc.add_table(rows=len(block.rows), cols=2)
            table.style = "Table Grid"
            for r, (left, right) in enumerate(block.rows):
                table.cell(r, 0).text = left
                table.cell(r, 1).text = right
                if r == 0:
                    for cell in table.rows[0].cells:
                        cell.paragraphs[0].runs[0].bold = True
        else:
            p = doc.add_paragraph()
            if block.text:
                run = p.add_run(block.text)
                run.bold = block.heading
            if block.heading:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.core_properties.title = path.stem
    doc.core_properties.author = "Brieflint fixtures"
    doc.save(path)


def twin_text(blocks: list[Block]) -> str:
    """One block per Word paragraph, in body.paragraphs order (table cells row by row)."""
    out: list[str] = []
    for block in blocks:
        if isinstance(block, Table):
            out.extend(cell for row in block.rows for cell in row)
        elif block.text:  # empty paragraphs can't be represented in the blank-line format
            out.append(block.text)
    return "\n\n".join(out) + "\n"


def check_roundtrip(blocks: list[Block], path: Path) -> None:
    """The .docx keeps every character (NBSP, double spaces) the twin has."""
    doc = Document(str(path))
    from_doc = [p.text for p in doc.paragraphs if p.text]
    for table in doc.tables:
        from_doc.extend(c.text for row in table.rows for c in row.cells)
    expected = [b.text for b in blocks if isinstance(b, Para) and b.text]
    expected += [cell for b in blocks if isinstance(b, Table) for row in b.rows for cell in row]
    if sorted(from_doc) != sorted(expected):
        raise SystemExit(f"{path.name}: text changed on the way into the .docx")


def main() -> None:
    TWINS.mkdir(parents=True, exist_ok=True)
    wanted = set(sys.argv[1:]) or {"1", "2", "3"}
    for number, blocks, docx_name, twin_name in (
        ("1", FIXTURE_1, "fixture1_mata.docx", "mata_excerpt_word.txt"),
        ("2", FIXTURE_2, "fixture2_clean.docx", "clean_excerpt_word.txt"),
        ("3", fixture_3(), "fixture3_altered.docx", "altered_excerpt_word.txt"),
    ):
        if number not in wanted:
            continue
        path = HERE / docx_name
        write_docx(blocks, path)
        check_roundtrip(blocks, path)
        (TWINS / twin_name).write_text(twin_text(blocks), encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(HERE.parents[1])} and tests/fixtures/{twin_name}")


if __name__ == "__main__":
    main()
