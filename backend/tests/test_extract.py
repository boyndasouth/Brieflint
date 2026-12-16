from pathlib import Path

import pytest
from eyecite import get_citations

from brieflint.extract import _shape_pass, extract, paragraphs_from_text
from brieflint.models import Paragraph

FIXTURES = Path(__file__).parent / "fixtures"


def _extract(text: str):
    return extract(paragraphs_from_text(text))


# --- What eyecite itself does with fake reporters (DECISIONS D7 context) -------------


@pytest.mark.parametrize(
    "text",
    [
        "See Smith v. Jones, 982 N.E.4th 701 (Ill. 2019).",
        "See Smith v. Jones, 475 F.6th 972 (9th Cir. 2019).",
    ],
)
def test_eyecite_drops_nonexistent_reporter_series(text):
    # This is why D7 exists: eyecite returns nothing, so the cite would silently vanish.
    assert get_citations(text) == []


@pytest.mark.parametrize(
    ("text", "cite"),
    [
        ("See Smith v. Jones, 9999 F.3d 12 (9th Cir. 2019).", "9999 F.3d 12"),
        ("See Smith v. Jones, 925 F.4th 1339 (11th Cir. 2015).", "925 F.4th 1339"),
    ],
)
def test_eyecite_keeps_real_series_with_impossible_volume_or_year(text, cite):
    cites = get_citations(text)
    assert [c.matched_text() for c in cites] == [cite]


# --- extraction --------------------------------------------------------------------


def test_kinds_resolution_and_paragraphs():
    text = (
        "Varghese v. China Southern Airlines Co., 925 F.3d 1339 (11th Cir. 2019). Id. at 1345.\n\n"
        "Miller v. United Airlines, Inc., 174 F.3d 366, 371-72 (2d Cir. 1999). "
        "See 28 U.S.C. § 1927; 100 Harv. L. Rev. 12 (1990). Varghese, supra. "
        "Miller, 174 F.3d at 368."
    )
    cites = {c.matched_text: c for c in _extract(text)}
    full = cites["925 F.3d 1339"]
    assert (full.kind, full.paragraph_id, full.lookup_key) == ("full", "p1", "925 F.3d 1339")
    assert full.case_name == "Varghese v. China Southern Airlines Co."
    assert (full.year, full.court) == (2019, "ca11")
    assert cites["Id. at 1345"].kind == "id"
    assert cites["Id. at 1345"].resolves_to == full.id
    assert cites["174 F.3d at 368"].kind == "short"
    assert cites["174 F.3d at 368"].resolves_to == cites["174 F.3d 366"].id
    assert cites["174 F.3d 366"].paragraph_id == "p2"
    supra = next(c for c in cites.values() if c.kind == "supra")
    assert supra.resolves_to == full.id
    assert cites["28 U.S.C. § 1927"].kind == "statute"
    assert cites["100 Harv. L. Rev. 12"].kind == "other"
    ids = [c.id for c in _extract(text)]
    assert ids == [f"c{i}" for i in range(1, len(ids) + 1)]


def test_year_comes_from_the_cites_own_parenthetical():
    # eyecite attaches 1821 to "134 U.S. 1" here; the parenthetical right after it says 1890.
    text = (
        "See Cohens v. Virginia, 19 U.S. (6 Wheat.) 264 (1821), "
        "Hans v. State of Louisiana, 134 U.S. 1 (1890)."
    )
    hans = next(c for c in _extract(text) if c.matched_text == "134 U.S. 1")
    assert hans.year == 1890


def test_paragraph_ids_follow_blank_lines():
    paras = paragraphs_from_text("One.\n\n\nTwo.\r\n\r\nThree.")
    assert [(p.id, p.text) for p in paras] == [("p1", "One."), ("p2", "Two."), ("p3", "Three.")]


def test_explicit_paragraph_ids_are_kept():
    paras = [
        Paragraph(id="a", text="Intro."),
        Paragraph(id="b", text="Ashcroft v. Iqbal, 556 U.S. 662 (2009)."),
    ]
    (c,) = extract(paras)
    assert (c.paragraph_id, c.matched_text) == ("b", "556 U.S. 662")


# --- matched_text is the raw document text (M2: the add-in searches for it in Word) ---------


@pytest.mark.parametrize(
    "raw_cite",
    [
        "556 U.S. 662",  # non-breaking space, common in briefs
        "556 U.S.  662",  # double space
        "556 U.S.  662",
        "556 U.S.​ 662",  # zero-width space next to a space (eyecite collapses both)
    ],
)
def test_matched_text_is_raw_slice(raw_cite):
    para = f"Intro  text.  See Ashcroft v. Iqbal, {raw_cite}, 678 (2009). More."
    (c,) = extract([Paragraph(id="p0", text=para)])
    assert c.matched_text == raw_cite
    assert c.matched_text in para
    assert c.lookup_key == "556 U.S. 662"  # lookups still use the normalized cite


def test_raw_slice_in_later_paragraph_and_short_cite():
    paras = [
        Paragraph(id="p0", text="Ashcroft  v. Iqbal, 556 U.S. 662 (2009)."),
        Paragraph(id="p3", text="Tabs\tand  spaces.  Iqbal,  556  U.S.  at  678."),
    ]
    full, short = extract(paras)
    assert (full.paragraph_id, full.matched_text) == ("p0", "556 U.S. 662")
    assert short.paragraph_id == "p3"
    assert short.matched_text in paras[1].text
    assert short.resolves_to == full.id


def test_raw_slice_failure_falls_back_per_cite(monkeypatch, caplog):
    """A mapping failure never fails the document: that cite gets the normalized text."""
    import brieflint.extract as ex

    real = ex._raw_spans

    def broken_for_p0(raw: str):
        spans = real(raw)
        return spans[:-1] if raw.startswith("Broken") else spans  # wrong length for p0 only

    monkeypatch.setattr(ex, "_raw_spans", broken_for_p0)
    paras = [
        Paragraph(id="p0", text="Broken: Ashcroft v. Iqbal, 556 U.S. 662 (2009)."),
        Paragraph(id="p1", text="Fine: Bell Atl. Corp. v. Twombly, 550 U.S. 544 (2007)."),
    ]
    with caplog.at_level("WARNING", logger="brieflint.extract"):
        first, second = extract(paras)
    assert first.matched_text == "556 U.S. 662"  # normalized fallback
    assert first.lookup_key == "556 U.S. 662"
    assert second.matched_text == "550 U.S. 544"  # unaffected
    assert [r.getMessage() for r in caplog.records] == [
        "matched_text: raw-slice mapping failed in paragraph p0; using normalized text"
    ]


# --- D7 shape pass --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "reporter"),
    [
        ("See Smith v. Jones, 982 N.E.4th 701 (Ill. 2019).", "N.E.4th"),
        ("Doe v. Roe, 475 F.6th 972, 980 (9th Cir. 2021).", "F.6th"),
        ("The court agreed. 671 F. Supp. 4th 395, 411 (Tex. Ct. App. 1982).", "F. Supp. 4th"),
        ("In re Smith, 88 Mass. App. 4th 260 (2004).", "Mass. App. 4th"),
    ],
)
def test_shape_pass_catches_nonexistent_series(text, reporter):
    (c,) = [c for c in _extract(text) if c.unknown_series]
    assert c.kind == "full"
    assert c.reporter == reporter
    assert c.lookup_key is None  # never sent to CourtListener


def test_shape_pass_keeps_case_name_and_year():
    (c,) = _extract("See Smith v. Jones, 982 N.E.4th 701 (Ill. 2019).")
    assert c.case_name == "Smith v. Jones"
    assert c.year == 2019
    assert c.full_text == "Smith v. Jones, 982 N.E.4th 701"


@pytest.mark.parametrize(
    "text",
    [
        "See 42 U.S.C. § 1983; 28 C.F.R. 35.130 (2020).",
        "Pub. L. No. 111-148, 124 Stat. 119 (2010).",
        "Martinez v. Delta Airlines, Inc., 2019 WL 4639462 (Tex. App. Sept. 25, 2019).",
        "United States v. Baker, 2012 U.S. Dist. LEXIS 17409 (W.D. Mich. 2012).",
        "Smith, Note, 100 Harv. L. Rev. 12 (1990); 75 Fed. Reg. 1234 (2010).",
        "Cal. Civ. Proc. Code 425.16 (2019); 12 Cal. Code Regs. 300 (2021).",
        "In 2019 the parties met 12 times. The plan cost 5 million. (2019).",
        "Shaboon v. Egyptair, 2013 IL App (1st) 111279-U (Ill. App. Ct. 2013).",
    ],
)
def test_shape_pass_skips_non_case_shapes(text):
    assert not [c for c in _extract(text) if c.unknown_series]


def test_shape_pass_skips_spans_eyecite_already_found():
    text = "Ashcroft v. Iqbal, 556 U.S. 662 (2009)."
    taken = [c.span() for c in get_citations(text)]
    assert _shape_pass(text, taken) == []


def test_shape_pass_has_zero_hits_on_clean_fixture():
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    assert [c.matched_text for c in _extract(text) if c.unknown_series] == []


# --- D10-P3 / P6: names and years in string cites ------------------------------------------


def test_p3_string_cite_names_come_from_next_to_each_cite():
    text = (
        "See Cohens v. Virginia, 19 U.S. (6 Wheat.) 264 (1821), Hans v. State of Louisiana, "
        "134 U.S. 1 (1890), and Alden v. Maine, 527 U.S. 706 (1999)."
    )
    names = {c.matched_text: c.case_name for c in _extract(text)}
    assert names["134 U.S. 1"] == "Hans v. State of Louisiana"
    assert names["527 U.S. 706"] == "Alden v. Maine"


def test_p3_cite_with_no_name_nearby_keeps_no_name():
    (c,) = _extract("The Supreme Court said so long ago. 134 U.S. 1 (1890).")
    assert c.case_name is None


def test_p3_does_not_reach_into_the_previous_sentence():
    (c,) = _extract("The court so held. Hans v. Louisiana, 134 U.S. 1 (1890).")
    assert c.case_name == "Hans v. Louisiana"


def test_p6_no_year_without_the_cites_own_parenthetical():
    (c,) = _extract("Brewer v. Smith, 332 F. App'x 296, 310 n.9 (6th Cir. stating that).")
    assert c.year is None


def test_eyecite_overlap_warning_drops_citation_text(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    import brieflint.extract  # noqa: F401  (installs the filter)

    with caplog.at_level(logging.WARNING, logger="eyecite.helpers"):
        logging.getLogger("eyecite.helpers").warning(
            "Unknown overlap case. Last cite: %s. Current: %s", "Secret v. Brief", "1 U.S. 1"
        )
    assert "Secret" not in caplog.text
    assert "citation text omitted" in caplog.text


# --- D34 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Congress called it alarming (141 Cong. Rec. 14570 (1995)), and acted.",
        "See H.R. Rep. No. 104-378, at 12 (1995); see also 60 Fed. Reg. 1234 (Jan. 5, 1995).",
        "The rule changed. 42 Op. Att'y Gen. 112 (1962); 55 Comp. Gen. 307 (1975).",
        "Smith v. Jones applied 28 Fed. R. Civ. 12 (2009) here.",
    ],
)
def test_non_case_sources_are_not_flagged_as_fake_reporters(text):
    assert not [c for c in _extract(text) if c.unknown_series]


@pytest.mark.parametrize(
    ("lead", "rest"),
    [
        (
            "The single case cited by Schlumberger, ",
            "Doe v. A Corp., 709 F.2d 1043 (5th Cir. 1983)",
        ),
        ("The language quoted in Smith, ", "Jones v. Brown, 500 F.3d 100 (2d Cir. 2007)"),
        ("As relied upon by Acme, ", "Jones v. Brown, 500 F.3d 100 (2d Cir. 2007)"),
    ],
)
def test_citing_source_before_the_name_is_not_part_of_it(lead, rest):
    (c,) = _extract(lead + rest + ", is instructive.")
    assert c.case_name == rest.split(",")[0]
    assert c.full_text == rest


def test_comma_in_name_without_a_citing_phrase_is_kept():
    (c,) = _extract("Smith, Jones v. Brown, 500 F.3d 100 (2d Cir. 2007), holds.")
    assert c.case_name == "Smith, Jones v. Brown"
