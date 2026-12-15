"""M1 exit check: fixture 1 flags every fake cite as `problem`; fixture 2 has zero problems.

Replays recorded CourtListener responses (tests/recorded/); never calls the live API.
"""

from collections import Counter

import httpx
import pytest
import respx
from conftest import FIXTURES, mock_recorded_lookup, mock_recorded_opinions

from brieflint.cache import SQLiteCache
from brieflint.courtlistener import CourtListener
from brieflint.existence import NOT_FOUND_UNCOVERED_MESSAGE, VENDOR_UNINDEXED_MESSAGE
from brieflint.extract import paragraphs_from_text
from brieflint.pipeline import run_check
from brieflint.ratelimit import Budget, LimitConfig

# The fake cites in Mata v. Avianca, No. 22-cv-1461 (PKC) (S.D.N.Y.), as the court listed them:
# Order to Show Cause, ECF 31 (May 4, 2023), and Opinion and Order on Sanctions, ECF 54
# (June 22, 2023) ¶¶ 13-14, 29.
MATA_FAKE_CITES = [
    "925 F.3d 1339",  # "Varghese v. China Southern Airlines Co., Ltd."
    "2013 IL App (1st) 111279-U",  # "Shaboon v. Egyptair"
    "905 F. Supp. 2d 121",  # "Peterson/Petersen v. Iran Air" (real cite: U.S. v. ISS Marine)
    "2019 WL 4639462",  # "Martinez v. Delta Airlines, Inc."
    "2017 WL 2418825",  # "Estate of Durden v. KLM Royal Dutch Airlines"
    "174 F.3d 366",  # "Miller v. United Airlines, Inc."
    "516 F.3d 1237",  # "Zicherman v. Korean Air Lines Co., Ltd."
    "738 F.2d 1153",  # "Holliday v. Atl. Capital Corp." (real cite: Gibbs v. Maxwell House)
    "92 F.3d 1074",  # "Hyatt v. N. Cent. Airlines"
    "772 F.3d 1278",  # "Zaunbrecher v. Transocean Offshore Deepwater Drilling"
    "556 F.2d 713",  # "Gen. Wire Spring Co. v. O'Neal Steel, Inc."
]


async def run_fixture(stem: str, text_stem: str | None = None):
    """Run a fixture (or its Word twin, `text_stem`) against the recorded lookups of `stem`."""
    clock_t = [0.0]

    async def sleep(s: float) -> None:
        clock_t[0] += s

    budget = Budget(LimitConfig(), clock=lambda: clock_t[0], sleep=sleep)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        mock_recorded_opinions(router)
        cl = CourtListener("test-token", budget, client=httpx.AsyncClient(), sleep=sleep)
        text = (FIXTURES / f"{text_stem or stem}.txt").read_text(encoding="utf-8")
        try:
            return await run_check(paragraphs_from_text(text), cl=cl, cache=SQLiteCache())
        finally:
            await cl.aclose()


async def test_fixture1_flags_every_fake_cite():
    """Every fake cite is `problem`, except where the free data can't prove it (D10):
    Westlaw numbers (P1: CourtListener doesn't index them) and the Illinois neutral cite
    (P2: a 404 outside well-covered reporters is a warning, not proof)."""
    run = await run_fixture("mata_excerpt")
    by_cite = {r.matched_text: r for r in run.results if r.kind == "full"}
    assert sorted(by_cite) == sorted(MATA_FAKE_CITES)
    expected = {c: "problem" for c in MATA_FAKE_CITES}
    expected["2019 WL 4639462"] = "unverifiable"
    expected["2017 WL 2418825"] = "unverifiable"
    expected["2013 IL App (1st) 111279-U"] = "warning"
    assert {c: by_cite[c].verdict for c in MATA_FAKE_CITES} == expected
    for wl in ("2019 WL 4639462", "2017 WL 2418825"):
        assert by_cite[wl].findings[0].summary == VENDOR_UNINDEXED_MESSAGE
    assert by_cite["2013 IL App (1st) 111279-U"].findings[0].summary == (
        NOT_FOUND_UNCOVERED_MESSAGE
    )
    hyatt = by_cite["92 F.3d 1074"].findings
    assert any(f.summary.startswith("No case by this name at this citation.") for f in hyatt)
    # Short forms inherit the full cite's result.
    for r in run.results:
        if r.kind in ("id", "short", "supra"):
            assert r.resolves_to is not None
            assert r.verdict == "problem"


async def test_fixture2_has_zero_problems():
    run = await run_fixture("clean_excerpt")
    problems = {
        r.matched_text: [f.summary for f in r.findings]
        for r in run.results
        if r.verdict == "problem"
    }
    assert problems == {}
    verdicts = {r.matched_text: r.verdict for r in run.results}
    assert verdicts["28 U.S.C. § 1927"] == "not_checked"
    assert verdicts["18 U.S.C. § 505"] == "not_checked"


# --- M2 Word twins (fixtures/word/make_docx.py): same verdicts, plus anchoring cases -----------


def _norm(s: str) -> str:
    return " ".join(s.split())


@pytest.mark.parametrize("stem", ["mata_excerpt", "clean_excerpt"])
async def test_word_twin_matches_original(stem):
    """The .docx fixtures only repeat cites, so every cite keeps the original fixture's verdict
    and case-level (C1/C2) reasons; the extra text exercises Word anchoring. Quote findings
    belong to one occurrence of a cite (M3), so a repeat without the quote has none."""
    original = await run_fixture(stem)
    twin = await run_fixture(stem, f"{stem}_word")

    def key(r):
        return (r.verdict, [f.summary for f in r.findings if f.check != "quote"])

    by_cite = {}
    for r in original.results:
        by_cite.setdefault(_norm(r.matched_text), key(r))
    for r in twin.results:
        assert by_cite[_norm(r.matched_text)] == key(r)
    assert {_norm(r.matched_text) for r in twin.results} == set(by_cite)

    texts = [r.matched_text for r in twin.results]
    assert any("\u00a0" in t for t in texts), "a cite with a non-breaking space"
    assert any("  " in t for t in texts), "a cite with a double space"
    per_paragraph = Counter((r.paragraph_id, r.matched_text) for r in twin.results)
    assert max(per_paragraph.values()) == 2, "the same cite twice in one paragraph"
    # Table cells are their own paragraphs, after the body text: a repeated cite lands there.
    last_body_para = max(int(r.paragraph_id[1:]) for r in original.results)
    assert sum(int(r.paragraph_id[1:]) > last_body_para + 1 for r in twin.results) == 2


# --- M3 exit check: C3 quote fidelity ---------------------------------------------------------


def _quote_findings(run):
    return [(r, f) for r in run.results for f in r.findings if f.check == "quote"]


async def test_fixture2_every_quote_passes_and_verdicts_are_unchanged():
    run = await run_fixture("clean_excerpt")
    quotes = _quote_findings(run)
    assert len(quotes) == 8
    for r, f in quotes:
        assert f.status == "pass", (r.matched_text, f.summary)
        assert f.evidence is not None and f.evidence.verified
    # Verdicts as at M2 (DECISIONS D11 exit check): quotes passing changes nothing.
    assert [r.verdict for r in run.results] == ["verified"] * 8 + [
        "not_checked",
        "verified",
        "not_checked",
        "verified",
    ]


@pytest.mark.parametrize("text_stem", ["altered_excerpt", "altered_excerpt_word"])
async def test_fixture3_altered_quote_is_a_problem_with_diff(text_stem):
    run = await run_fixture("altered_excerpt", text_stem)
    storey = next(r for r in run.results if r.matched_text == "347 F.3d 370")
    assert storey.verdict == "problem"
    (f,) = [f for f in storey.findings if f.check == "quote"]
    assert f.status == "fail" and f.summary == "Quote not found in opinion."
    assert f.evidence is not None and f.evidence.verified
    changed = [(d.op, d.brief.strip(), d.opinion.strip()) for d in f.quote.diff if d.op != "equal"]
    assert ("insert", "", "not") in changed  # the brief dropped the opinion's "not"
    assert f.quote.brief_text.startswith("Incorrect legal statements are sanctionable")


@pytest.mark.parametrize("text_stem", ["altered_excerpt", "altered_excerpt_word"])
async def test_fixture3_correct_quotes_pass_and_short_forms_inherit(text_stem):
    run = await run_fixture("altered_excerpt", text_stem)
    by_id = {r.id: r for r in run.results}
    quotes = _quote_findings(run)
    assert len(quotes) == 8
    passed = [(r.kind, f.quote.brief_text[:20]) for r, f in quotes if f.status == "pass"]
    assert len(passed) == 7  # brackets, ellipsis, (emphasis added), Id., short cite, supra
    assert {k for k, _ in passed} == {"full", "short", "id", "supra"}
    for r in run.results:
        if r.kind in ("short", "id", "supra"):
            target = by_id[r.resolves_to]
            assert r.resolved == target.resolved and r.resolved is not None
    kinds = {r.kind: by_id[r.resolves_to].matched_text for r in run.results if r.resolves_to}
    assert kinds == {"short": "496 U.S. 384", "id": "347 F.3d 370", "supra": "479 F.3d 179"}
    # The misattributed proposition (Fishoff) is for M4's C4; at M3 it must not break anything.
    fishoff = next(r for r in run.results if r.matched_text == "634 F.3d 647")
    assert fishoff.verdict == "verified"
    assert sum(r.verdict == "problem" for r in run.results) == 1
    # Only cases with quotes are fetched: Cooter, Muhammad, Storey, Reich (not ATSI, Fishoff).
    assert run.opinion_requests == 4
