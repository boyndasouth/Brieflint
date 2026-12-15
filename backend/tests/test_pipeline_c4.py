"""C4 in the pipeline (DECISIONS D19-D25): fixtures 1-3 with recorded CourtListener and recorded
Groq responses. Never calls a live service."""

import httpx
import pytest
import respx
from conftest import FIXTURES, mock_recorded_lookup, mock_recorded_opinions, recorded_llm
from test_nli import StubNLI

from brieflint.cache import SQLiteCache
from brieflint.claims import Claim
from brieflint.courtlistener import CourtListener
from brieflint.extract import paragraphs_from_text
from brieflint.opinion_text import OpinionLoad
from brieflint.pipeline import _fetch_priority, run_check
from brieflint.proposition import OVER_LIMIT
from brieflint.ratelimit import Budget, LimitConfig

ATSI = 2475  # cited only inside "(quoting …)" in fixture 3


@pytest.fixture(autouse=True)
def _groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "replay")  # providers() needs a key; calls are replayed


async def run(stem, *, cache=None, llm_stems=None, **kw):
    async def sleep(s):
        return None

    budget = Budget(LimitConfig(), sleep=sleep)
    with respx.mock(assert_all_called=False) as router:
        mock_recorded_lookup(router, stem)
        route = mock_recorded_opinions(router)
        cl = CourtListener("test-token", budget, client=httpx.AsyncClient(), sleep=sleep)
        complete = recorded_llm(*(llm_stems or [stem]))
        text = (FIXTURES / f"{stem}.txt").read_text(encoding="utf-8")
        try:
            r = await run_check(
                paragraphs_from_text(text),
                cl=cl,
                cache=cache or SQLiteCache(),
                llm_complete=complete,
                **kw,
            )
        finally:
            await cl.aclose()
    fetched = [int(c.request.url.params["cluster"]) for c in route.calls]
    return r, fetched, complete


def c4(result):
    return [f for f in result.findings if f.check == "proposition"]


def by_cite(run_):
    return {r.matched_text: r for r in run_.results}


async def test_fixture3_misattributed_proposition_is_a_problem_with_verified_evidence():
    """M4 exit check (backend side)."""
    r, fetched, _ = await run("altered_excerpt")
    cites = by_cite(r)
    fishoff = cites["634 F.3d 647"]
    (f,) = c4(fishoff)
    assert fishoff.verdict == "problem"
    assert (f.status, f.stage, f.proposition.label) == ("fail", "llm", "not_addressed")
    assert f.evidence is not None and f.evidence.verified
    assert {t.term: t.hits for t in f.proposition.key_terms} == {
        "award attorney": 0,
        "attorney fee": 0,
        "prevailing party": 0,
        "claim fail": 0,
    }
    # The altered quote is a C3 problem, and C4 agrees, with the opinion's passage verified.
    (storey,) = c4(cites["347 F.3d 370"])
    assert storey.proposition.label == "contradicts" and storey.evidence.verified
    assert "not sanctionable" in storey.proposition.passage_text
    # Only those two are problems.
    assert sorted(x.matched_text for x in r.results if x.verdict == "problem") == [
        "347 F.3d 370",
        "634 F.3d 647",
    ]
    assert ATSI not in fetched  # D19: never fetched for a "(quoting X)" cite
    assert r.stages == {"llm": 8} and r.llm_downgrades == {}
    # D26: the Reich supra answer (re-recorded with prompt v2) quotes the opinion's own "..." and
    # now verifies piece by piece, in order, in one passage.
    reich = cites["supra, at 188"]
    (rf,) = c4(reich)
    assert reich.verdict == "verified" and rf.evidence.verified and " … " in rf.evidence.snippet


async def test_fixture2_has_no_problems_and_shows_only_verified_text():
    r, fetched, complete = await run("clean_excerpt")
    verdicts = {x.matched_text: x.verdict for x in r.results}
    assert "problem" not in verdicts.values()
    assert verdicts["682 F.3d 170"] == "warning"  # Star Mark: string cite, not addressed (weak)
    # DeBartolo: the judge quoted one continuous span (prompt v2), but the opinion's OCR reads
    # "x-espect" for "respect", so the quote can't be verified (D26: OCR stays unverifiable).
    assert verdicts["186 F.3d 157"] == "unverifiable"
    assert r.llm_downgrades == {"evidence_unverified": 1}
    for x in r.results:
        for f in c4(x):
            if f.proposition.passage_text:
                assert f.evidence.verified
            if f.evidence is not None:
                assert f.evidence.verified
    assert sorted(set(fetched)) == [112457, 112616, 205969, 765484, 783938, 797051, 802160, 8441479]
    assert len(complete.calls) == 10


async def test_fixture1_fetches_no_opinion_for_wrong_cases():
    """D19 item 4: every resolved cite in fixture 1 is a different case (name_mismatch)."""
    r, fetched, complete = await run("mata_excerpt", llm_stems=["altered_excerpt"])
    assert fetched == [] and complete.calls == []
    assert all(not c4(x) for x in r.results)


async def test_cap_reached_says_a_rerun_checks_more_and_a_rerun_does():
    """D19 item 5 and the approval's item 5: the cap leaves C4 unknown with a message saying a
    rerun will check more, and a rerun on the same cache does."""
    cache = SQLiteCache()
    r1, f1, _ = await run("clean_excerpt", cache=cache, max_opinion_fetches=5)
    assert len(f1) == 5 and r1.propositions_over_limit == 3  # C3 spent the cap
    over = [f for x in r1.results for f in c4(x) if f.summary == OVER_LIMIT]
    assert len(over) == 3
    assert "running the check again will check more citations" in OVER_LIMIT
    assert all(x.verdict == "unverifiable" for x in r1.results if any(f in over for f in c4(x)))
    r2, f2, _ = await run("clean_excerpt", cache=cache, max_opinion_fetches=5)
    assert len(f2) == 3 and r2.propositions_over_limit == 0


async def test_fast_depth_runs_no_c4_and_privacy_mode_no_llm():
    r, fetched, complete = await run("clean_excerpt", depth="fast")
    assert all(not c4(x) for x in r.results) and complete.calls == []
    r, _, complete = await run("altered_excerpt", privacy_mode=True, nli=StubNLI())
    assert complete.calls == [] and r.llm_calls == {}
    assert r.stages == {"nli": 8}
    assert all(f.status == "unknown" for x in r.results for f in c4(x))


async def test_no_nli_and_no_llm_means_c4_does_not_run(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    r, fetched, _ = await run("clean_excerpt")
    assert r.propositions_unavailable and all(not c4(x) for x in r.results)
    assert len(fetched) == 5  # C3's cases only
    r, _, _ = await run("clean_excerpt", privacy_mode=True)
    assert r.propositions_unavailable


def test_fetch_priority_order():
    def k(where="previous_sentence", signal="plain"):
        return Claim("c", "x y z", True, signal, "", where)

    loaded = {7: OpinionLoad("ok")}
    assert _fetch_priority(k(), 7, loaded) == 0
    assert _fetch_priority(k(where="parenthetical"), 1, loaded) == 1
    assert _fetch_priority(k(), 1, loaded) == 2
    assert _fetch_priority(k(signal="weak"), 1, loaded) == 3
