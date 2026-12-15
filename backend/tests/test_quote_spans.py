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


# --- D17: record sources, two quotes in a row, ownership strength -----------------------------

SMITH = "Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 2000)"


def quotes_of(*paragraphs: str):
    doc = extract_document([Paragraph(id=f"p{i}", text=t) for i, t in enumerate(paragraphs, 1)])
    return doc, attach_quotes(doc.text, doc.citations)


def record_quote(lead: str) -> tuple[str | None, str | None]:
    """(owner, where) of a quote introduced by `lead` and followed by a case cite."""
    _, qs = quotes_of(f"{SMITH}. {lead} “the defendant failed to rebut the presumption.” {SMITH}.")
    q = qs[0]
    return q.owner, q.where


def test_record_sources_own_no_quote():
    leads = [
        "Here, the district court found that",
        "The District Court held that",
        "The trial court ruled that",
        "The bankruptcy court concluded that",
        "The magistrate judge recommended that",
        "The court below reasoned that",
        "The jury was instructed that",
        "The PSR noted that",
        "The presentence report stated that",
        "The ALJ found that",
    ]
    for lead in leads:
        assert record_quote(lead) == (None, "record"), lead


def test_the_court_and_the_supreme_court_are_not_record_sources():
    for lead in ("The Court held that", "As the Supreme Court explained,", "The court held that"):
        owner, where = record_quote(lead)
        assert owner is not None and where != "record", lead


def test_record_cites_right_after_the_quote_own_it():
    records = ("(App. at 202 n.3)", "A12.", "JA 45.", "J.A. 45.", "R. 3.", "ECF No. 12.", "Tr. 7.")
    for record in records:
        _, qs = quotes_of(
            f"{SMITH}, held that sanctions apply because “the plaintiffs do not challenge the "
            f"repudiation of their loan at all.” {record}"
        )
        assert (qs[0].owner, qs[0].where) == (None, "record"), record


def test_terminal_quote_then_another_quote_isnt_claimed_by_the_later_cite():
    """Sample row 226: the PSR quote, a footnote marker, then a quote from the cited case."""
    doc, qs = quotes_of(
        "The report specifically noted that “the defendant has no history of mental or emotional "
        "problems.”{22} “Given the complete absence of facts, this Court cannot find that this "
        f"condition is reasonably related to sentencing.” {SMITH}."
    )
    first, second = qs
    assert first.owner is None
    assert second.owner is not None and second.strong


def test_two_quotes_in_one_sentence_still_share_the_cite_but_the_first_is_weak():
    doc, qs = quotes_of(
        "Sanctionable “legal contentions” are those not “warranted by existing law or by a "
        f"nonfrivolous argument.” {SMITH}."
    )
    assert [q.owner is not None for q in qs] == [True, True]
    assert [q.strong for q in qs] == [False, True]


def test_strength_by_position():
    _, qs = quotes_of(f"Courts agree that “the rule is settled law in this circuit.” {SMITH}.")
    assert qs[0].where == "next_sentence" and qs[0].strong
    _, qs = quotes_of(f"In {SMITH}, the court said “the rule is settled law in this circuit.”")
    assert qs[0].where == "before" and not qs[0].strong
    _, qs = quotes_of(f"{SMITH} (holding that “the rule is settled law in this circuit”).")
    assert qs[0].where == "parenthetical" and qs[0].strong


def test_id_ends_a_sentence():
    """Sample row 74: "Id. Here, the District Court found that “...”" isn't owned by Id."""
    _, qs = quotes_of(
        f"{SMITH}. Id. Here, the court said that “the defendant failed to rebut the presumption.”"
    )
    assert qs[0].owner is None


def test_id_skips_a_quoting_parenthetical():
    """Sample row 277: Id. after "(quoting in part Mullane ...)" means Freeman, not Mullane."""
    doc, _ = quotes_of(
        "Notice must give them an opportunity to present their objections. Freeman v. FDIC, "
        "56 F.3d 1394, 1398 (D.C. Cir. 1995) (quoting in part Mullane v. Central Hanover Bank & "
        "Trust Co., 339 U.S. 306, 314 (1950)). The court did not reach it because “the Freemans "
        "do not make a due process argument.” Id."
    )
    by_text = {c.matched_text: c for c in doc.citations}
    idc = next(c for c in doc.citations if c.kind == "id")
    assert idc.resolves_to == by_text["56 F.3d 1394"].id


def test_id_after_a_statute_keeps_eyecites_answer():
    doc, _ = quotes_of(f"{SMITH}; see 28 U.S.C. § 1332. Id.")
    idc = next(c for c in doc.citations if c.kind == "id")
    statute = next(c for c in doc.citations if c.kind == "statute")
    assert idc.resolves_to == statute.id


def test_id_after_a_record_cite_is_the_record():
    """Sample row 266: "… crosscheck” Br. App’x 23. … “in some systems …” Id." is the record."""
    _, qs = quotes_of(
        f"{SMITH}. The court noted sex “is just one of many fields used to crosscheck” identity. "
        "Br. App’x 23. Likewise, the fact that “in some systems the gender field isn’t even used "
        "or reliable” hardly renders the policy arbitrary. Id."
    )
    assert [(q.owner, q.where) for q in qs] == [(None, None), (None, "record")]


def test_id_after_a_case_cite_is_still_the_case():
    doc, qs = quotes_of(
        f"{SMITH}. The fact that “the rule is settled law in this circuit” is decisive. Id."
    )
    assert qs[0].owner is not None
