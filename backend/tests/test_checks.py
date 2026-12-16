"""C1 existence + D7, C2 metadata and verdict rules."""

from datetime import datetime

import pytest

from brieflint import existence, metadata
from brieflint.courtlistener import LookupResult
from brieflint.extract import EditionRange, ExtractedCitation
from brieflint.models import Finding
from brieflint.outcome import CheckOutcome
from brieflint.ratelimit import BUDGET_MESSAGE
from brieflint.verdict import decide

CLUSTER = {
    "id": 1,
    "absolute_url": "/opinion/1/ashcroft-v-iqbal/",
    "case_name": "Ashcroft v. Iqbal",
    "case_name_full": "Ashcroft, Former Attorney General, et al. v. Iqbal et al.",
    "date_filed": "2009-05-18",
}


def cite(**kw) -> ExtractedCitation:
    base = dict(
        id="c1",
        paragraph_id="p1",
        matched_text="556 U.S. 662",
        full_text="Ashcroft v. Iqbal, 556 U.S. 662 (2009)",
        kind="full",
        start=0,
        lookup_key="556 U.S. 662",
        reporter="U.S.",
        volume="556",
        case_name="Ashcroft v. Iqbal",
        year=2009,
    )
    base.update(kw)
    return ExtractedCitation(**base)


def ed(name: str, start: int, end: int | None) -> EditionRange:
    return EditionRange(name, datetime(start, 1, 1), datetime(end, 12, 31) if end else None)


# --- D7 local checks ------------------------------------------------------------------


def test_no_such_reporter_is_a_problem():
    o = existence.local_check(cite(unknown_series=True, reporter="N.E.4th", lookup_key=None))
    assert o is not None and o.signal == "no_such_reporter"
    assert o.finding.summary == "No such reporter: N.E.4th."
    assert decide("full", [o]) == "problem"


def test_date_check_is_off_by_default():
    c = cite(reporter="F.4th", year=2015, editions=[ed("F.4th", 2021, None)])
    assert existence.local_check(c) is None


def test_date_check_wording_before_start():
    c = cite(reporter="F.4th", year=2015, editions=[ed("F.4th", 2021, None)])
    o = existence.local_check(c, date_check=True)
    assert o is not None and o.signal == "reporter_out_of_range"
    assert o.finding.summary == (
        "This reporter series began in 2021, so a 2015 case can't appear in it."
    )


def test_date_check_wording_after_end():
    c = cite(reporter="F.", year=1950, editions=[ed("F.", 1880, 1924)])
    o = existence.local_check(c, date_check=True)
    assert o is not None
    assert o.finding.summary == (
        "This reporter series ended in 1924, so a 1950 case can't appear in it."
    )


@pytest.mark.parametrize("year", [2020, 2021, 2026])
def test_date_check_grace_year_at_start(year):
    c = cite(reporter="F.4th", year=year, editions=[ed("F.4th", 2021, None)])
    assert existence.local_check(c, date_check=True) is None


def test_date_check_grace_year_at_end():
    c = cite(reporter="F.", year=1925, editions=[ed("F.", 1880, 1924)])
    assert existence.local_check(c, date_check=True) is None


def test_date_check_skips_early_us_reports():
    c = cite(volume="40", year=1841, editions=[ed("U.S.", 1875, None)])
    assert existence.local_check(c, date_check=True) is None


# --- C1 from Citation Lookup --------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "signal", "status", "verdict"),
    [
        (LookupResult("k", "ok", 200, [CLUSTER]), "found", "pass", "verified"),
        (LookupResult("k", "ok", 404), "not_found", "fail", "problem"),
        (LookupResult("k", "ok", 300, [CLUSTER, CLUSTER]), "ambiguous", "unknown", "warning"),
        (LookupResult("k", "ok", 400), "unknown_reporter", "unknown", "unverifiable"),
        (LookupResult("k", "unparsed"), "unknown_reporter", "unknown", "unverifiable"),
        (LookupResult("k", "budget"), "budget_exhausted", "unknown", "unverifiable"),
        (LookupResult("k", "error"), "lookup_error", "unknown", "unverifiable"),
    ],
)
def test_from_lookup(result, signal, status, verdict):
    o = existence.from_lookup(cite(), result)
    assert (o.signal, o.finding.status) == (signal, status)
    assert decide("full", [o]) == verdict


def test_found_carries_verified_record_evidence():
    o = existence.from_lookup(cite(), LookupResult("k", "ok", 200, [CLUSTER]))
    assert o.finding.evidence is not None
    assert o.finding.evidence.verified is True
    assert o.finding.evidence.source_url == (
        "https://www.courtlistener.com/opinion/1/ashcroft-v-iqbal/"
    )


def test_budget_message_is_plain_english():
    o = existence.from_lookup(cite(), LookupResult("k", "budget"))
    assert o.finding.summary == BUDGET_MESSAGE == "Checking limit reached. Try again later."


def test_not_found_names_the_cite():
    o = existence.from_lookup(cite(lookup_key="925 F.3d 1339"), LookupResult("k", "ok", 404))
    assert o.finding.summary == "No case found at 925 F.3d 1339."


# --- C2 metadata ------------------------------------------------------------------------


def found():
    return existence.from_lookup(cite(), LookupResult("k", "ok", 200, [CLUSTER]))


def signals(outcomes):
    return [o.signal for o in outcomes]


def test_metadata_all_match():
    out = metadata.check(cite(), CLUSTER)
    assert signals(out) == ["name_ok", "year_ok"]
    assert all(o.finding.evidence and o.finding.evidence.verified for o in out)


def test_metadata_wrong_case_at_real_cite():
    c = cite(case_name="Petersen v. Iran Air", year=2012)
    record = {**CLUSTER, "case_name": "United States v. ISS Marine Services, Inc."}
    record.pop("case_name_full")
    out = metadata.check(c, record)
    assert "name_mismatch" in signals(out)
    assert decide("full", [found(), *out]) == "problem"


def test_metadata_partial_name_and_year_off_are_warnings():
    c = cite(case_name="Ashcroft v. Javaid Iqbal Holdings Group", year=2008)
    out = metadata.check(c, CLUSTER)
    assert set(signals(out)) <= {"name_partial", "name_ok", "year_mismatch"}
    assert "year_mismatch" in signals(out)
    assert decide("full", [found(), *out]) == "warning"


@pytest.mark.parametrize(
    ("brief", "record"),
    [
        ("Cooter & Gell v. Hartmarx Corp.", "Cooter & Gell v. Hartmarx Corp."),
        ("Begier v. I.R.S.", "Begier v. Internal Revenue Service"),
        ("Muhammad v. Walmart Stores East, L.P.", "Muhammad v. Walmart Stores East, L.P."),
        (
            "Star Mark Mgmt., Inc. v. Koon Chun Hing Kee Soy & Sauce Factory, Ltd.",
            "Star Mark Management, Inc. v. Koon Chun Hing Kee Soy & Sauce Factory, Ltd.",
        ),
        ("United States v. Reich", "United States v. Reich"),
        ("Hans v. State of Louisiana", "Hans v. Louisiana"),
    ],
)
def test_name_similarity_tolerates_abbreviations(brief, record):
    assert metadata.name_similarity(brief, [record]) >= metadata.NAME_MISMATCH_BELOW


@pytest.mark.parametrize(
    ("brief", "record"),
    [
        ("Varghese v. China Southern Airlines Co.", "J.D. v. Azar"),
        ("Miller v. United Airlines, Inc.", "Greenleaf v. Garlock, Inc."),
        ("Holliday v. Atl. Capital Corp.", "Gibbs v. Maxwell House"),
    ],
)
def test_name_similarity_flags_different_cases(brief, record):
    assert metadata.name_similarity(brief, [record]) < metadata.NAME_MISMATCH_BELOW


def test_court_compared_only_when_record_has_one():
    c = cite(court="ca2")
    assert "court_mismatch" not in signals(metadata.check(c, CLUSTER))
    out = metadata.check(c, {**CLUSTER, "court_id": "ca9"})
    assert "court_mismatch" in signals(out)
    out = metadata.check(c, {**CLUSTER, "court": "https://x/api/rest/v4/courts/ca2/"})
    assert "court_ok" in signals(out)


# --- verdict rules ----------------------------------------------------------------------


def outcome(signal, status="unknown", verified=False):
    from brieflint.models import Evidence

    ev = Evidence(snippet="x", source_url="u", verified=verified)
    return CheckOutcome(
        signal, Finding(check="existence", status=status, summary=signal, evidence=ev)
    )


def test_statutes_and_others_are_not_checked():
    assert decide("statute", []) == "not_checked"
    assert decide("other", [outcome("not_found")]) == "not_checked"


def test_problem_beats_everything():
    assert decide("full", [outcome("not_found"), outcome("budget_exhausted")]) == "problem"


def test_a_real_finding_beats_a_check_that_could_not_run():
    """D35: unverifiable never hides a finding; the check that couldn't run is a note."""
    from brieflint.verdict import notes

    near = outcome("quote_near_miss", "fail")
    uncertain = CheckOutcome(
        "prop_uncertain", Finding(check="proposition", status="unknown", summary="Undecided.")
    )
    assert decide("full", [outcome("found", "pass", verified=True), near, uncertain]) == "warning"
    assert decide("full", [outcome("ambiguous"), outcome("lookup_error")]) == "warning"
    assert decide("full", [outcome("quote_not_found", "fail"), uncertain]) == "problem"
    assert decide("full", [outcome("found", "pass", verified=True), uncertain]) == "unverifiable"
    assert notes("warning", [near, uncertain]) == ["Proposition couldn't be checked: Undecided."]
    assert notes("unverifiable", [uncertain]) == []
    assert notes("warning", [near]) == []


def test_verified_requires_verified_evidence():
    assert decide("full", [outcome("found", "pass", verified=True)]) == "verified"
    assert decide("full", [outcome("found", "unknown", verified=False)]) == "unverifiable"
    assert decide("full", []) == "unverifiable"


# --- D9: ambiguous (300) cites resolved by case name -------------------------------------

HYATT_CANDIDATES = [  # recorded for 92 F.3d 1074 (tests/recorded/mata_excerpt...)
    {"id": 1, "case_name": "Grilli v. Metropolitan Life Insurance", "date_filed": "1996-07-31"},
    {"id": 2, "case_name": "Wyatt v. Fetner", "date_filed": "1996-08-08"},
    {"id": 3, "case_name": "Wyatt Ex Rel. Rawlins v. Rogers", "date_filed": "1996-08-08"},
]


def run_lookup(c, clusters):
    from brieflint.pipeline import _apply_lookup

    return _apply_lookup(c, LookupResult("k", "ok", 300, clusters))


def test_d9_exactly_one_name_match_resolves_to_it():
    c = cite(case_name="Wyatt v. Fetner", year=1996, lookup_key="92 F.3d 1074")
    outcomes, cluster = run_lookup(c, HYATT_CANDIDATES)
    assert cluster is HYATT_CANDIDATES[1]
    assert signals(outcomes) == ["found", "name_ok", "year_ok"]
    assert "3 cases share this citation" in outcomes[0].finding.summary
    assert decide("full", outcomes) == "verified"


def test_d9_no_name_match_is_a_problem():
    c = cite(case_name="Hyatt v. N. Cent. Airlines", year=1996, lookup_key="92 F.3d 1074")
    outcomes, cluster = run_lookup(c, HYATT_CANDIDATES)
    assert cluster is None
    assert signals(outcomes) == ["ambiguous", "name_mismatch"]
    assert outcomes[1].finding.summary.startswith("No case by this name at this citation.")
    assert outcomes[1].finding.evidence is not None and outcomes[1].finding.evidence.verified
    assert decide("full", outcomes) == "problem"


def test_d9_several_name_matches_stay_a_warning():
    dupes = [  # e.g. an opinion and its amended version, as CourtListener lists them
        {"id": 1, "case_name": "United States v. McCoy", "date_filed": "2003-01-24"},
        {"id": 2, "case_name": "United States v. McCoy", "date_filed": "2002-12-20"},
    ]
    c = cite(case_name="United States v. McCoy", year=2003)
    outcomes, cluster = run_lookup(c, dupes)
    assert cluster is None
    assert signals(outcomes) == ["ambiguous"]
    assert decide("full", outcomes) == "warning"


def test_d9_partial_match_or_no_brief_name_stays_a_warning():
    partial = [{"id": 1, "case_name": "Wyatt Holdings v. Fetner Group", "date_filed": "1996"}]
    c = cite(case_name="Wyatt v. Fetner Partners Limited Trust", year=1996)
    sim = metadata.name_similarity(c.case_name, [partial[0]["case_name"]])
    assert metadata.NAME_MISMATCH_BELOW <= sim < metadata.NAME_OK_FROM
    for case_name, clusters in (
        (c.case_name, partial + HYATT_CANDIDATES[:1]),
        (None, HYATT_CANDIDATES),
    ):
        outcomes, cluster = run_lookup(cite(case_name=case_name, year=1996), clusters)
        assert (cluster, signals(outcomes)) == (None, ["ambiguous"])
        assert decide("full", outcomes) == "warning"


def test_evidence_verifies_names_with_escaped_characters():
    from brieflint.evidence import make_evidence, record_text

    record = {"case_name": 'Taylor v. Harbour Pointe Homeowners Ass\x92n "HP"', "id": 9}
    assert make_evidence(record["case_name"], record_text(record), "").verified


# --- D10 ------------------------------------------------------------------------------------


def test_p1_westlaw_and_lexis_not_found_are_unverifiable():
    for reporter, key in (
        ("WL", "2019 WL 4639462"),
        ("U.S. Dist. LEXIS", "2012 U.S. Dist. LEXIS 1"),
    ):
        c = cite(reporter=reporter, lookup_key=key, case_name="Martinez v. Delta Airlines, Inc.")
        o = existence.from_lookup(c, LookupResult(key, "ok", 404))
        assert o.signal == "vendor_unindexed"
        assert o.finding.summary == (
            "CourtListener doesn't index Westlaw/Lexis numbers. "
            "Check this citation in Westlaw or Lexis."
        )
        assert decide("full", [o]) == "unverifiable"


def test_p2_not_found_outside_well_covered_reporters_is_a_warning():
    c = cite(reporter="N.W.", lookup_key="78 N.W. 853")
    o = existence.from_lookup(c, LookupResult("k", "ok", 404))
    assert (o.signal, decide("full", [o])) == ("not_found_uncovered", "warning")
    for reporter in ("U.S.", "F.3d", "F. Supp. 2d"):
        o = existence.from_lookup(cite(reporter=reporter), LookupResult("k", "ok", 404))
        assert decide("full", [o]) == "problem"


def test_p4_agency_acronym_matches_full_name():
    sim = metadata.name_similarity(
        "Sierra Club v. EPA", ["Sierra Club v. Environmental Protection Agency"]
    )
    assert sim >= metadata.NAME_OK_FROM
    sim = metadata.name_similarity(
        "Feed Ass'n v. OSHA",
        ["National Grain & Feed Ass'n v. Occupational Safety & Health Administration"],
    )
    assert sim >= metadata.NAME_OK_FROM


def test_p4_acronym_does_not_match_an_unrelated_party():
    # Curated OSHA expands to its real name, never to a party that happens to share initials.
    assert metadata.expand_acronyms("Smith v. OSHA", ["Smith v. Ohio State Highway Authority"]) == (
        "Smith v. Occupational Safety and Health Administration"
    )
    sim = metadata.name_similarity("Smith v. OSHA", ["Smith v. Ohio State Highway Authority"])
    assert sim < metadata.NAME_OK_FROM
    # Initials fallback (not in the table) needs 3+ letters that spell a run of record words.
    assert metadata.expand_acronyms("Doe v. XYZ", ["Doe v. Roe"]) == "Doe v. XYZ"
    assert metadata.expand_acronyms("Doe v. LLC", ["Doe v. Long Lake Co."]) == "Doe v. LLC"


def test_p5_true_duplicates_resolve():
    dupe = {
        "case_name": "United States v. Solis",
        "date_filed": "2002-07-18",
        "citations": [{"volume": 299, "reporter": "F.3d", "page": "420"}],
    }
    clusters = [{**dupe, "id": 1}, {**dupe, "id": 2}]
    outcomes, cluster = run_lookup(cite(case_name="United States v. Solis", year=2002), clusters)
    assert cluster is clusters[0]
    assert decide("full", outcomes) == "verified"


def test_p5_same_name_different_dates_stays_a_warning():
    clusters = [
        {"id": 1, "case_name": "United States v. Solis", "date_filed": "2002-07-18"},
        {"id": 2, "case_name": "United States v. Solis", "date_filed": "2002-08-06"},
    ]
    outcomes, cluster = run_lookup(cite(case_name="United States v. Solis", year=2002), clusters)
    assert cluster is None and decide("full", outcomes) == "warning"


def test_p6_year_off_by_one_is_a_warning_not_verified():
    c = cite(year=2008)  # Iqbal was decided in 2009
    outcomes = [found(), *metadata.check(c, CLUSTER)]
    assert "year_mismatch" in signals(outcomes)
    assert decide("full", outcomes) == "warning"
