"""C3 quote matching (DECISIONS D14, D13 item 8). Offline."""

from brieflint.evidence import normalize
from brieflint.opinion_text import OpinionText, clean_markup
from brieflint.quotes import (
    MIN_WORDS,
    MSG_FAIL,
    MSG_FAIL_WEAK,
    MSG_NEAR,
    MSG_PASS,
    NOTE_CASE,
    NOTE_CITATION,
    NOTE_FOOTNOTE,
    NOTE_HYPHEN,
    NOTE_SPELLING,
    SPELLING_VARIANTS,
    check_quote,
    parse_quote,
    spelling_variant,
)
from brieflint.verdict import decide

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


# --- D18: brackets inside words, spelling variants (cases from the M3 live sample) ------------
# Opinion passages are short excerpts of the CourtListener text of each case.

BEGIN = (
    "Our deferential substantive review of sentences is enabled by our insistence, as part of our "
    "procedural review, that the district court produce a record sufficient to demonstrate its "
    "rational and meaningful consideration of the § 3553(a) factors. Merced, 603 F.3d at 215."
)
FREEMAN = (
    "Madison’s $740,000 loan to the Freemans upon which the FDIC seeks to foreclose. It is "
    "undisputed that the Free-mans did not file any of these claims through the administrative "
    "claims process prior to their filing of this lawsuit. On its face, then, § 1821(d) bars any "
    "court from hearing the Freemans’ claims."
)
MCLAUGHLIN = (
    "There is not a strong basis to impute the company’s receipts to McLaughlin based on the "
    "theory that he benefited indirectly from the company’s incoming cash flow. McLaughlin’s "
    "company, EquipLink, was never indicted in this case."
)
BOSTIC = (
    "It appears that the majority view on the subject of “where the breach took place” in "
    "contract actions is as follows:\n[T]he place where a cause of action for breach of contract "
    "arises is generally — almost universally — the place where the contract is to be performed."
)
ELKIND = (
    "reiterating the language of Texas Gulf Sulphur that the disclosed information must be "
    "“reasonably certain to have a substantial effect on the market price of the security.”"
)
DOE = (
    "The assertion of ethical barriers to Doe’s attempt to vindicate his personal claims creates "
    "a conflict with another fundamental policy: the availability of a legal forum for the "
    "adjudication of rights."
)


def test_bracketed_suffix_is_an_alteration_not_a_word_change():
    q = (
        "produce[s] a record sufficient to demonstrate its rational and meaningful "
        "consideration of the § 3553(a) factors."
    )
    o = check(q, op(BEGIN, "020lead"))
    assert o.finding.status == "pass", o.finding.quote.diff


def test_empty_brackets_inside_a_word_are_an_alteration():
    q = (
        "It is undisputed that the Freemans did not file . . . th[is] [declaratory] claim[] "
        "through the administrative claims process prior to their filing of this lawsuit."
    )
    o = check(q, op(FREEMAN))
    assert o.finding.status == "pass", o.finding.quote.diff


def test_one_letter_capitalization_and_punctuation_brackets_still_work():
    frags = parse_quote("[T]he court[,] held that produce[s] is fine")
    assert frags[0].text.startswith("The court held that")  # [T] kept, [,] dropped
    assert [f.gap_before for f in frags] == ["start", "bracket"]


def test_spelling_variant_passes_with_a_note():
    q = (
        "basis to impute the company's receipts to McLaughlin based on the theory that he "
        "benefitted indirectly from the company's incoming cash flow"
    )
    o = check(q, op(MCLAUGHLIN))
    assert o.finding.status == "pass"
    assert NOTE_SPELLING in o.finding.quote.notes


def test_spelling_list_is_short_and_exact():
    assert spelling_variant("judgement", "judgment")
    assert spelling_variant("travelled", "traveled")
    assert not spelling_variant("benefited", "benefit")
    assert not spelling_variant("vital", "important")
    assert len(SPELLING_VARIANTS) <= 20


def test_real_word_differences_still_warn():
    """Clean-labelled in LePhantomCite, but the brief really differs: must stay warnings."""
    bostic = (
        "the place where a cause of action for breach of contract arises is generally — almost "
        "universally — the place where the contract is performed."
    )
    elkind = "not reasonably certain to have a substantial effect on the market price"
    doe = "availability of a legal forum for the adjudication of his rights"
    for quote, text in ((bostic, BOSTIC), (elkind, ELKIND), (doe, DOE)):
        o = check(quote, op(text))
        assert (o.finding.status, o.finding.summary) == ("fail", MSG_NEAR), quote


def test_weak_ownership_caps_a_failed_match_at_warning():
    """D17 item 7: not found + uncertain owner -> warning, saying it may be from elsewhere."""
    q = "Courts must always award fees to the prevailing party whenever any claim fails."
    url = "https://example.test/opinion/7/"
    strong = check_quote(q, [op()], url)
    weak = check_quote(q, [op()], url, strong=False)
    assert (strong.signal, strong.finding.summary) == ("quote_not_found", MSG_FAIL)
    assert (weak.signal, weak.finding.summary) == ("quote_not_found_weak", MSG_FAIL_WEAK)
    assert decide("full", [strong]) == "problem"
    assert decide("full", [weak]) == "warning"
    # A near miss is a warning either way; a pass stays a pass.
    near = "The fact that a legal theory is a long shot does not always mean it is sanctionable."
    assert check_quote(near, [op()], url, strong=False).signal == "quote_near_miss"
