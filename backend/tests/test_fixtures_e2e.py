"""M1 exit check: fixture 1 flags every fake cite as `problem`; fixture 2 has zero problems.

Replays recorded CourtListener responses (tests/recorded/); never calls the live API.
"""

import httpx
import respx
from conftest import FIXTURES, mock_recorded_lookup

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


async def run_fixture(stem: str):
    clock_t = [0.0]

    async def sleep(s: float) -> None:
        clock_t[0] += s

    budget = Budget(LimitConfig(), clock=lambda: clock_t[0], sleep=sleep)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        cl = CourtListener("test-token", budget, client=httpx.AsyncClient(), sleep=sleep)
        text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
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
