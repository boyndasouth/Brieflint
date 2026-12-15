"""C3 quote matching (DECISIONS D14, D13 item 8). Offline."""

from brieflint.evidence import normalize
from brieflint.opinion_text import OpinionText, clean_markup
from brieflint.quotes import (
    MIN_WORDS,
    MSG_FAIL,
    MSG_NEAR,
    MSG_PASS,
    NOTE_CASE,
    NOTE_CITATION,
    NOTE_FOOTNOTE,
    NOTE_HYPHEN,
    check_quote,
    parse_quote,
)

OPINION = (
    "We review the imposition of sanctions for abuse of discretion. The fact that a legal theory "
    "is a long shot does not necessarily mean it is sanctionable. Smith v. Jones, 123 F.3d 456, "
    "460 (2d Cir. 2000). The court must consider whether the attorney conducted an objectively "
    "reasonable inquiry into the facts and the law.12 Rule 11 is “not a fee-shifting "
    "statute” and its central purpose is to deter baseless filings in district court. "
    "Filing papers without taking the necessary care in their preparation is a separate abuse "
    "of the judicial system, subject to separate sanction."
)
DISSENT = (
    "I respectfully dissent. The majority ignores that every filing carries a heavy burden of "
    "candor toward the tribunal and the public."
)


def op(text: str = OPINION, type_: str = "010combined", author: str = "Pooler") -> OpinionText:
    return OpinionText(1, 7, type_, author, "html_with_citations", text)


def check(quote: str, *opinions: OpinionText):
    return check_quote(quote, list(opinions) or [op()], "https://example.test/opinion/7/")


def test_exact_quote_passes_with_verified_evidence_from_the_opinion():
    o = check("whether the attorney conducted an objectively reasonable inquiry into the facts")
    assert o.signal == "quote_ok" and o.finding.status == "pass"
    assert o.finding.summary == MSG_PASS
    ev = o.finding.evidence
    assert ev.verified and ev.snippet in OPINION
    assert o.finding.quote.opinion_text == ev.snippet and o.finding.quote.notes == []


def test_bracketed_capital_passes_without_a_note_unbracketed_gets_one():
    bracketed = check("[T]he court must consider whether the attorney conducted an inquiry")
    assert bracketed.signal == "quote_near_miss"  # "an inquiry" vs "an objectively reasonable"
    ok = check("[T]he fact that a legal theory is a long shot does not necessarily mean")
    assert ok.signal == "quote_ok" and ok.finding.quote.notes == []
    unbracketed = check("the fact that a legal theory is a long shot does not necessarily mean")
    assert unbracketed.signal == "quote_ok" and unbracketed.finding.quote.notes == [NOTE_CASE]


def test_ellipsis_fragments_match_in_order():
    o = check("Filing papers without taking . . . care in their preparation is a separate abuse")
    assert o.signal == "quote_ok"
    assert o.finding.evidence.verified and " … " in o.finding.evidence.snippet
    assert [d.op for d in o.finding.quote.diff].count("gap") == 1


def test_ellipsis_fragments_out_of_order_are_a_near_miss():
    o = check(
        "separate abuse of the judicial system, subject to separate sanction . . . We review "
        "the imposition of sanctions for abuse of discretion"
    )
    assert o.signal == "quote_near_miss"


def test_multi_word_bracket_is_a_gap_and_sic_is_dropped():
    o = check(
        "[Courts] must consider whether the attorney conducted an objectively reasonable [sic]"
    )
    assert o.signal == "quote_ok"


def test_changed_word_is_a_near_miss_with_word_diff():
    o = check("The fact that a legal theory is a long shot does not always mean it is sanctionable")
    assert o.signal == "quote_near_miss" and o.finding.summary == MSG_NEAR
    changed = [
        (d.op, d.brief.strip(), d.opinion.strip()) for d in o.finding.quote.diff if d.op != "equal"
    ]
    assert changed == [("replace", "always", "necessarily")]
    assert o.finding.evidence.verified


def test_added_word_without_ellipsis_is_a_near_miss():
    o = check("Rule 11 is not a fee-shifting statute and its sole central purpose is to deter")
    assert o.signal == "quote_near_miss"
    assert ("delete", "sole") in [(d.op, d.brief.strip()) for d in o.finding.quote.diff]


def test_fabricated_long_quote_is_not_found():
    o = check("Courts should always award attorney fees to any prevailing defendant in every case")
    assert o.signal == "quote_not_found" and o.finding.summary == MSG_FAIL
    assert o.finding.status == "fail"


def test_short_quote_exact_passes_else_unknown():
    assert check("abuse of discretion").signal == "quote_ok"
    o = check("abuse of judicial power")
    assert len(o.finding.quote.brief_text.split()) < MIN_WORDS
    assert o.signal == "quote_too_short" and o.finding.status == "unknown"


def test_footnote_marker_in_opinion_passes_with_note():
    o = check("objectively reasonable inquiry into the facts and the law. Rule 11 is not a")
    assert o.signal == "quote_ok" and NOTE_FOOTNOTE in o.finding.quote.notes


def test_omitted_internal_citation_passes_with_note():
    o = check(
        "a long shot does not necessarily mean it is sanctionable. The court must consider "
        "whether the attorney"
    )
    assert o.signal == "quote_ok" and NOTE_CITATION in o.finding.quote.notes


def test_hyphenation_and_quote_marks_pass():
    o = check('a legal theory is a long-shot does not necessarily mean it is "sanctionable"')
    assert o.signal == "quote_ok" and NOTE_HYPHEN in o.finding.quote.notes
    split = op(OPINION.replace("sanctionable", "sanc-\ntionable"))
    o = check("a legal theory is a long shot does not necessarily mean it is sanctionable", split)
    assert o.signal == "quote_ok"
    o = check("Rule 11 is not a fee-shifting statute and its central purpose is to deter")
    assert o.signal == "quote_ok"  # the opinion's internal quotation marks were dropped


def test_quote_only_in_dissent_is_a_warning_naming_the_judge():
    lead = op(type_="020lead", author="Pooler")
    dissent = OpinionText(2, 7, "040dissent", "Jacobs", "html_with_citations", DISSENT)
    o = check_quote(
        "every filing carries a heavy burden of candor toward the tribunal",
        [lead, dissent],
        "u",
    )
    assert o.signal == "quote_minority_opinion"
    assert o.finding.summary == (
        "This language is from the dissent (Judge Jacobs), not the majority opinion."
    )
    assert o.finding.quote.opinion_type == "dissent" and o.finding.quote.opinion_author == "Jacobs"


def test_quote_in_both_majority_and_combined_reports_majority():
    lead = op(type_="020lead", author="O'Connor")
    combined = op(OPINION + " " + DISSENT, type_="010combined", author="")
    o = check_quote(
        "We review the imposition of sanctions for abuse of discretion", [lead, combined], "u"
    )
    assert o.signal == "quote_ok" and o.finding.quote.opinion_type == "lead"


def test_parse_quote_fragments():
    frags = parse_quote("[T]he rule . . . applies [to all filers] here [sic] … always")
    assert [f.text.strip() for f in frags] == ["The rule", "applies", "here", "always"]
    assert [f.gap_before for f in frags] == ["start", "ellipsis", "bracket", "ellipsis"]


def test_cp1252_dash_in_source_is_fixed():
    assert clean_markup("<p>care\x97not haste</p>") == "care—not haste"


def test_evidence_normalization_matches_snippet():
    o = check("Filing papers without taking the necessary care in their preparation")
    assert normalize(o.finding.evidence.snippet) in normalize(OPINION)
