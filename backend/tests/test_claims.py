"""Claims and signals for C4 (DECISIONS D20, D21). Offline: text only."""

import pytest
from conftest import FIXTURES

from brieflint import proposition
from brieflint.claims import Claim, extract_claims, signal_class
from brieflint.extract import ExtractedCitation, extract_document, paragraphs_from_text


def claims_of(text: str) -> list[tuple[str, Claim]]:
    doc = extract_document(paragraphs_from_text(text))
    out = extract_claims(doc.text, doc.citations)
    return [(c.matched_text, out[c.id]) for c in doc.citations if c.id in out]


def claims_for(text: str) -> tuple[dict[str, Claim], list[ExtractedCitation]]:
    doc = extract_document(paragraphs_from_text(text))
    return extract_claims(doc.text, doc.citations), doc.citations


def one(text: str) -> Claim:
    (only,) = [k for _, k in claims_of(text)]
    return only


SMITH = "Smith v. Jones, 123 F.3d 456, 460 (2d Cir. 1999)"
DOE = "Doe v. Roe, 234 F.3d 567 (2d Cir. 2000)"


# --- D20: where the claim comes from ------------------------------------------------------


def test_explanatory_parenthetical_is_the_claim_without_its_lead_in():
    k = one(f"Courts differ. {SMITH} (holding that a stay tolls the limitation period).")
    assert k.text == "a stay tolls the limitation period"
    assert (k.where, k.strong) == ("parenthetical", True)


def test_quoted_parenthetical_is_explanatory_but_court_and_reference_ones_are_not():
    k = one(f'Courts differ. {SMITH} ("A stay tolls the limitation period.").')
    assert k.where == "parenthetical" and "stay tolls" in k.text
    k = one(f"A stay tolls the limitation period. {SMITH} (per curiam).")
    assert k.where == "previous_sentence"


def test_citation_sentence_supports_the_previous_sentence():
    k = one(f"A stay tolls the limitation period. See {SMITH}.")
    assert k.text == "A stay tolls the limitation period."
    assert (k.where, k.strong, k.signal, k.signal_text) == (
        "previous_sentence",
        True,
        "plain",
        "See",
    )


def test_cite_ending_a_sentence_supports_the_text_before_it():
    k = one(f"The limitation period is tolled during a bankruptcy stay, {SMITH}.")
    assert k.text == "The limitation period is tolled during a bankruptcy stay"
    assert (k.where, k.strong) == ("sentence", True)


def test_long_sentence_keeps_the_last_clause_and_is_weak():
    lead = " ".join(["word"] * 60)
    k = one(f"{lead}; the limitation period is tolled during a stay, {SMITH}.")
    assert k.text == "the limitation period is tolled during a stay"
    assert (k.where, k.strong) == ("clause", False)


def test_string_cite_is_weak_for_each_cite_unless_it_has_its_own_parenthetical():
    ks = claims_of(
        f"A stay tolls the limitation period. See {SMITH}; {DOE} (holding that a stay tolls it)."
    )
    smith, doe = ks[0][1], ks[1][1]
    assert smith.text == "A stay tolls the limitation period." and not smith.strong
    assert (doe.where, doe.text, doe.strong) == ("parenthetical", "a stay tolls it", True)


def test_id_takes_its_own_sentence_and_is_weak_when_the_full_cite_is_far():
    near = claims_of(f"A stay tolls the period. {SMITH}. Courts agree on remand. Id. at 461.")
    assert near[1][1].text == "Courts agree on remand." and near[1][1].strong
    far = claims_of(f"A stay tolls the period. {SMITH}.\n\nCourts agree on remand. Id. at 461.")
    assert far[1][1].text == "Courts agree on remand." and not far[1][1].strong


def test_cite_inside_quoting_parenthetical_has_no_claim():
    ks = claims_of(f'Review is "exacting." {SMITH} (quoting {DOE}).')
    assert ks[0][1].skip is None
    assert ks[1][1].skip == "reference"


def test_too_short_claim_is_skipped():
    assert one(f"So held. {SMITH}.").skip == "no_claim"


# --- D21: signals -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("signal", "cls"),
    [
        ("", "plain"),
        ("See ", "plain"),
        ("See also ", "plain"),
        ("See, e.g., ", "plain"),
        ("E.g., ", "plain"),
        ("Accord ", "plain"),
        ("Cf. ", "weak"),
        ("See generally ", "weak"),
        ("Compare ", "weak"),
        ("But see ", "contrary"),
        ("But cf. ", "contrary"),
        ("Contra ", "contrary"),
    ],
)
def test_signal_classes(signal, cls):
    k = one(f"A stay tolls the limitation period. {signal}{SMITH}.")
    assert k.signal == cls
    if cls == "contrary":
        assert (k.skip, k.text) == ("contrary", "")
    else:
        assert k.text == "A stay tolls the limitation period."


def test_signal_carries_through_a_string_cite():
    ks = claims_of(f"A stay tolls the limitation period. Cf. {SMITH}; {DOE}.")
    assert [k.signal for _, k in ks] == ["weak", "weak"]
    ks = claims_of(f"A stay tolls the limitation period. See {SMITH}; but see {DOE}.")
    assert [k.signal for _, k in ks] == ["plain", "contrary"]


def test_signal_class_words():
    assert signal_class("But  see") == "contrary"
    assert signal_class("see generally") == "weak"
    assert signal_class("See, e.g.,") == "plain"


# --- fixtures -------------------------------------------------------------------------------


def _fixture(stem: str) -> dict[str, Claim]:
    return dict(claims_of((FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")))


def test_fixture3_claims():
    ks = _fixture("altered_excerpt")
    fishoff = ks["634 F.3d 647"]
    assert fishoff.text == (
        "A district court must award attorney's fees to the prevailing party whenever a claim "
        "fails on the merits."
    )
    assert (fishoff.strong, fishoff.signal, fishoff.where) == (True, "plain", "previous_sentence")
    assert ks["579 F.3d 143"].skip == "reference"  # ATSI, inside "(quoting …)"
    assert not ks["Id."].strong  # Storey's full cite is in another paragraph (D17)
    assert ks["supra, at 188"].strong


def test_fixture2_claims():
    ks = _fixture("clean_excerpt")
    assert ks["501 U.S. 32"].text == (
        "The court may also act under 28 U.S.C. § 1927 and its inherent power."
    )
    assert not ks["682 F.3d 170"].strong and not ks["186 F.3d 157"].strong  # string cite
    assert ks["Id."].text == 'An argument is frivolous only where it has "no chance of success."'


def test_contra_costa_is_a_name_not_a_signal():
    k = one("A stay tolls the limitation period. Contra Costa Cnty. v. Jones, 123 F.3d 456 (1999).")
    assert (k.signal, k.skip) == ("plain", None)


def test_id_after_a_record_cite_gets_no_claim() -> None:
    # Sample row 485: "See id." refers back to "App. 6", not to BASF (D17 item 1).
    text = (
        "Payment is due in 14 days. See BASF Corp. v. Old World Trading Co., 979 F.2d 615, 616 "
        "(7th Cir. 1992). The district court ruled otherwise. App. 6. The district court did not "
        "analyze the language of the sanctions order. See id."
    )
    out, cites = claims_for(text)
    i = next(c for c in cites if c.kind == "id")
    assert out[i.id].skip == "record"
    assert proposition.skipped(out[i.id]) is None  # no C4 finding at all
    full = next(c for c in cites if c.kind == "full")
    assert out[full.id].text == "Payment is due in 14 days."


def test_text_after_a_citation_sentence_is_the_next_claim() -> None:
    # Sample row 241: no sentence break after Reed's parenthetical, so the text that follows
    # sat in Reed's citation sentence. Johnson supports that text, not the sentence before Reed.
    text = (
        "Motive is immaterial when the state restricts speech. See Reed v. Town of Gilbert, "
        "576 U.S. 155, 165 (2015) (observing that the law targets the operation of laws. ”) "
        "The Supreme Court has rejected heightened pleading standards for claims under Section "
        "1983. Johnson v. City of Shelby, 574 U.S. 10, 11 (2014) (per curiam)."
    )
    out, cites = claims_for(text)
    johnson = next(c for c in cites if "574 U.S. 10" in c.matched_text)
    assert out[johnson.id].text == (
        "The Supreme Court has rejected heightened pleading standards for claims under "
        "Section 1983."
    )


def test_subsequent_history_after_a_cite_is_not_a_claim() -> None:
    text = (
        "Pro se pleadings are read liberally. Haines v. Kerner, 404 U.S. 519 (1972), aff'd sub "
        "nom. Other v. Case. Smith v. Jones, 1 F.3d 1 (1st Cir. 1993)."
    )
    out, cites = claims_for(text)
    smith = next(c for c in cites if "1 F.3d 1" in c.matched_text)
    assert "aff'd" not in out[smith.id].text


# --- D27: a parenthetical must state a proposition ----------------------------------------


def test_topic_parenthetical_is_not_a_claim() -> None:
    # Sample row 241: "(contrasting the two distinct First Amendment violations)".
    k = one(
        "There is a clear distinction between direct limits on speech and retaliation. "
        "See Colson v. Grohman, 174 F.3d 498, 508-09 (5th Cir. 1999) "
        "(contrasting the two distinct First Amendment violations)."
    )
    assert (k.skip, k.where, k.text) == ("no_claim", "parenthetical", "")
    assert proposition.skipped(k) is not None
    assert proposition.skipped(k).finding.summary == proposition.NO_CLAIM  # type: ignore[union-attr]


@pytest.mark.parametrize("verb", ["holding", "finding", "noting", "explaining", "recognizing"])
def test_proposition_verbs_make_a_claim_with_or_without_that(verb: str) -> None:
    for lead in (f"{verb} that", verb):
        k = one(f"Courts differ. {SMITH} ({lead} a stay tolls the limitation period).")
        assert k.skip is None and k.text == "a stay tolls the limitation period"


def test_any_ing_that_lead_in_and_quotations_are_claims() -> None:
    k = one(f"Courts differ. {SMITH} (reasoning that a stay tolls the limitation period).")
    assert k.text == "a stay tolls the limitation period"
    k = one(f"Courts differ. {SMITH} (affirming that a stay tolls the limitation period).")
    assert k.text == "a stay tolls the limitation period"  # "-ing that" states a proposition


def test_later_proposition_verb_in_a_topic_parenthetical_is_the_claim() -> None:
    k = one(
        f"Courts differ. {SMITH} (reversing summary judgment and holding that a stay tolls the "
        "limitation period)."
    )
    assert k.text == "a stay tolls the limitation period"


@pytest.mark.parametrize("verb", ["affirming", "denying", "discussing", "collecting"])
def test_topic_and_disposition_verbs_are_not_claims(verb: str) -> None:
    k = one(f"Courts differ. {SMITH} ({verb} summary judgment for the defendant on that claim).")
    assert k.skip == "no_claim"


def test_verb_lists_are_disjoint() -> None:
    from brieflint.claims import PROPOSITION_VERBS, TOPIC_VERBS

    assert not PROPOSITION_VERBS & TOPIC_VERBS
