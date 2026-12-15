"""Quote finding and ownership (DECISIONS D15). Offline: extraction only."""

from brieflint.extract import extract_document
from brieflint.models import Paragraph
from brieflint.quote_spans import attach_quotes, find_quotes


def owners(*paragraphs: str) -> list[tuple[str, str | None, bool, str | None]]:
    """(quote text, owner's matched_text, ambiguous, where) for each quote."""
    doc = extract_document([Paragraph(id=f"p{i}", text=t) for i, t in enumerate(paragraphs, 1)])
    by_id = {c.id: c for c in doc.citations}
    out = []
    for q in attach_quotes(doc.text, doc.citations):
        owner = by_id[q.owner].matched_text if q.owner else None
        out.append((q.text, owner, q.ambiguous, q.where))
    return out


def test_find_quotes_straight_and_curly_within_paragraphs():
    text = 'A “b c” d "e f" g "unclosed\n\nnext "h i"'
    spans = find_quotes(text)
    assert [text[s:e] for s, e in spans] == ["b c", "e f", "h i"]


def test_quote_then_citation_sentence():
    got = owners(
        "Courts agree that “the rule is settled law.” Smith v. Jones, 123 F.3d 456, "
        "460 (2d Cir. 2000)."
    )
    assert got == [("the rule is settled law.", "123 F.3d 456", False, "next_sentence")]


def test_quote_and_cite_in_same_sentence():
    got = owners('The test is "whether the rule applies," Smith v. Jones, 123 F.3d 456 (2000).')
    assert got == [("whether the rule applies,", "123 F.3d 456", False, "sentence")]


def test_quote_in_explanatory_parenthetical():
    got = owners(
        'Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 2000) (holding that "the rule applies '
        'here"); Brown v. Board, 347 U.S. 483 (1954).'
    )
    assert got == [("the rule applies here", "123 F.3d 456", False, "parenthetical")]


def test_quoting_parenthetical_owner_is_the_citing_case():
    got = owners(
        'A party must "stop, think and investigate." Doe v. Roe, 200 F.3d 10, 12 (2d Cir. '
        "2001) (quoting Cooter & Gell v. Hartmarx Corp., 496 U.S. 384, 398 (1990))."
    )
    assert got == [("stop, think and investigate.", "200 F.3d 10", False, "next_sentence")]


def test_emphasis_added_parenthetical_doesnt_take_the_quote():
    got = owners(
        'Courts must ask "whether the rule applies." Smith v. Jones, 123 F.3d 456, 460 '
        '(2d Cir. 2000) (emphasis added). The next quote "goes elsewhere entirely" here.'
    )
    assert got[0] == ("whether the rule applies.", "123 F.3d 456", False, "next_sentence")
    assert got[1][1] is None


def test_id_and_short_cite_across_paragraphs():
    got = owners(
        "Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 2000), sets the standard.",
        'The claim must have "some chance of success." Id. at 461.',
        'Rule 11 requires an "objectively reasonable inquiry." Smith, 123 F.3d at 462.',
    )
    assert got == [
        ("some chance of success.", "Id. at 461", False, "next_sentence"),
        ("objectively reasonable inquiry.", "123 F.3d at 462", False, "next_sentence"),
    ]


def test_quoted_paragraph_followed_by_citation_paragraph():
    got = owners(
        "“The rule is settled and applies to every filing in this court.”",
        "Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 2000).",
    )
    assert got[0][1] == "123 F.3d 456"


def test_signal_makes_owner_ambiguous():
    got = owners('The rule is "settled beyond any doubt." See Smith v. Jones, 123 F.3d 456 (2000).')
    assert got == [("settled beyond any doubt.", "123 F.3d 456", True, "next_sentence")]


def test_cite_before_quote_in_same_sentence():
    got = owners(
        'In Smith v. Jones, 123 F.3d 456 (2d Cir. 2000), the court held that "the rule '
        'applies to all filings."'
    )
    assert got == [("the rule applies to all filings.", "123 F.3d 456", False, "before")]


def test_quote_with_no_citation_nearby_has_no_owner():
    got = owners(
        'Smith v. Jones, 123 F.3d 456 (2d Cir. 2000). Plaintiffs say "this is unfair to '
        'them." The court disagreed. It then turned to other matters.'
    )
    assert got == [("this is unfair to them.", None, False, None)]


def test_prose_sentence_between_quote_and_cite_breaks_ownership():
    got = owners(
        'Plaintiffs say "this is unfair to them." The court in Smith v. Jones, 123 F.3d 456 '
        "(2000), disagreed."
    )
    assert got == [("this is unfair to them.", None, False, None)]


def test_single_word_quotes_are_ignored_and_nested_quotes_kept():
    got = owners(
        'The domain "cello.com" was registered. The court held that "a ‘bad faith’ '
        'intent is required." Storey v. Cello Holdings, L.L.C., 347 F.3d 370, 391 (2d Cir. 2003).'
    )
    assert got == [("a ‘bad faith’ intent is required.", "347 F.3d 370", False, "next_sentence")]


def test_quote_belonging_to_a_statute():
    got = owners('The statute bars "any false statement." 18 U.S.C. § 1001.')
    assert got[0][1] == "18 U.S.C. § 1001"
