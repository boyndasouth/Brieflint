"""C3 in the pipeline (DECISIONS D13-D15): fetch only quoted cases, once each, in document order,
within the cap and budget; short cites / Id. inherit across paragraphs. Recorded responses only.

The lookup cache is seeded from the recorded Citation Lookup responses, so these documents can
use any text around the fixture cites without a new lookup recording.
"""

import httpx
import respx
from conftest import FIXTURES, mock_recorded_opinions, recorded_exchanges

from brieflint.cache import SQLiteCache
from brieflint.courtlistener import CourtListener
from brieflint.extract import paragraphs_from_text
from brieflint.models import Paragraph
from brieflint.pipeline import run_check
from brieflint.ratelimit import BUDGET_MESSAGE, Budget, LimitConfig
from brieflint.verdict import summarize

STOREY = "Storey v. Cello Holdings, L.L.C., 347 F.3d 370, 391 (2d Cir. 2003)"
FISHOFF = "Fishoff v. Coty Inc., 634 F.3d 647, 654 (2d Cir. 2011)"
REICH = "United States v. Reich, 479 F.3d 179, 188 (2d Cir. 2007)"


async def seeded_cache() -> SQLiteCache:
    cache = SQLiteCache()
    for e in recorded_exchanges("clean_excerpt"):
        for row in e["json"]:
            key = row["normalized_citations"][0] if row.get("normalized_citations") else None
            if key:
                await cache.put_lookup(
                    key, row["status"], row["clusters"], row.get("error_message") or ""
                )
    return cache


def make_cl(config: LimitConfig | None = None, max_wait_s: float = 75.0) -> CourtListener:
    t = [0.0]

    async def sleep(s: float) -> None:
        t[0] += s

    budget = Budget(config or LimitConfig(), clock=lambda: t[0], sleep=sleep, max_wait_s=max_wait_s)
    return CourtListener("tok", budget, client=httpx.AsyncClient(), sleep=sleep)


async def run(paragraphs, **kw):
    cache = await seeded_cache()
    cl = kw.pop("cl", None) or make_cl()
    with respx.mock as router:
        route = mock_recorded_opinions(router)
        try:
            result = await run_check(paragraphs, cl=cl, cache=cache, **kw)
        finally:
            await cl.aclose()
    return result, route


def paras(*texts: str) -> list[Paragraph]:
    return [Paragraph(id=f"p{i}", text=t) for i, t in enumerate(texts, 1)]


async def test_fixture2_fetches_each_quoted_case_once():
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    result, route = await run(paragraphs_from_text(text))
    # Muhammad, Storey, Fishoff (+ its Id.), Cooter & Gell (2 quotes + a short cite), Reich.
    assert route.call_count == 5 and result.opinion_requests == 5
    assert result.quotes_checked == 8 and result.quotes_over_limit == 0
    clusters = [c.request.url.params["cluster"] for c in route.calls]
    assert len(set(clusters)) == 5
    # Star Mark, Simon DeBartolo and Chambers have no quotes: not fetched.
    assert {"802160", "765484", "112616"}.isdisjoint(clusters)


async def test_id_in_another_paragraph_checks_against_the_full_cite():
    result, route = await run(
        paras(
            f"Courts may sanction frivolous claims. {FISHOFF}.",
            'A claim is frivolous where it has "no chance of success." Id.',
            'But "[t]he fact that a legal theory is a long-shot does not necessarily mean it is '
            'sanctionable." Fishoff, 634 F.3d at 654.',
        )
    )
    by_kind = {r.kind: r for r in result.results}
    assert by_kind["id"].resolves_to == by_kind["full"].id
    assert [f.status for f in by_kind["id"].findings if f.check == "quote"] == ["pass"]
    assert [f.status for f in by_kind["short"].findings if f.check == "quote"] == ["pass"]
    assert route.call_count == 1


async def test_cap_fetches_in_document_order_and_counts_the_rest():
    result, route = await run(
        paras(
            f'"[M]erely incorrect legal statements are not sanctionable under Rule 11(b)(2)." '
            f"{STOREY}.",
            f'An argument is frivolous only where it has "no chance of success." {FISHOFF}.',
            f'The statute "is concerned . . . with protecting the integrity of a government '
            f'function." {REICH}.',
        ),
        max_opinion_fetches=1,
    )
    assert route.call_count == 1
    assert route.calls[0].request.url.params["cluster"] == "783938"  # Storey, first in order
    verdicts = [r.verdict for r in result.results]
    assert verdicts == ["verified", "unverifiable", "unverifiable"]
    for r in result.results[1:]:
        (q,) = [f for f in r.findings if f.check == "quote"]
        assert q.summary == BUDGET_MESSAGE and q.status == "unknown"
    assert result.quotes_over_limit == 2
    assert summarize(result.results, quotes_over_limit=2).quotes_over_limit == 2
    assert result.budget_degraded is False  # our own cap, not CourtListener's budget


async def test_budget_exhausted_marks_quotes_unverifiable_and_degraded():
    cl = make_cl(LimitConfig(per_minute=1, per_hour=1, per_day=1), max_wait_s=5)
    result, route = await run(
        paras(
            f'"[M]erely incorrect legal statements are not sanctionable under Rule 11(b)(2)." '
            f"{STOREY}.",
            f'The statute "is concerned . . . with protecting the integrity of a government '
            f'function." {REICH}.',
        ),
        cl=cl,
    )
    assert route.call_count == 1
    assert [r.verdict for r in result.results] == ["verified", "unverifiable"]
    assert result.budget_degraded is True and result.quotes_over_limit == 1


async def test_existence_depth_fetches_nothing():
    """The eval-only C1/C2 depth (D19 item 1) keeps the M1 numbers comparable."""
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    result, route = await run(paragraphs_from_text(text), depth="existence")
    assert route.call_count == 0 and result.quotes_checked == 0
    assert all(f.check != "quote" for r in result.results for f in r.findings)


async def test_fast_depth_is_c1_to_c3():
    """D19: depth=fast checks quotes but not propositions."""
    text = (FIXTURES / "clean_excerpt.txt").read_text(encoding="utf-8")
    result, route = await run(paragraphs_from_text(text), depth="fast")
    assert route.call_count == 5 and result.quotes_checked == 8
    assert all(f.check != "proposition" for r in result.results for f in r.findings)


async def test_signal_before_cite_is_ambiguous_and_fetches_nothing():
    result, route = await run(
        paras(f'Sanctions require "no chance of success" at all. See {FISHOFF}.')
    )
    assert route.call_count == 0
    (r,) = result.results
    (q,) = [f for f in r.findings if f.check == "quote"]
    assert q.status == "unknown" and q.summary == "Couldn't tell which case this quote is from."
    assert r.verdict == "verified"  # an unclear owner doesn't change the verdict (D15)


async def test_altered_quote_is_a_problem_with_diff_and_verified_evidence():
    result, _ = await run(
        paras(
            '"Under Rule 11, a court must always sanction an attorney for any misstatement of '
            'law in a filing, however minor." Muhammad v. Walmart Stores East, L.P., 732 F.3d '
            "104, 108 (2d Cir. 2013)."
        )
    )
    (r,) = result.results
    (q,) = [f for f in r.findings if f.check == "quote"]
    assert r.verdict == "problem" and q.summary == "Quote not found in opinion."
    assert q.evidence is not None and q.evidence.verified
    assert any(d.op != "equal" for d in q.quote.diff)


async def test_near_miss_is_a_warning():
    result, _ = await run(
        paras(
            '"Under Rule 11, a court may punish an attorney for, among other things, '
            'misrepresenting facts or making frivolous legal arguments." Muhammad v. Walmart '
            "Stores East, L.P., 732 F.3d 104, 108 (2d Cir. 2013)."
        )
    )
    (r,) = result.results
    (q,) = [f for f in r.findings if f.check == "quote"]
    assert r.verdict == "warning" and q.summary == "Quote differs from the opinion."
    assert [(d.brief.strip(), d.opinion.strip()) for d in q.quote.diff if d.op == "replace"] == [
        ("punish", "sanction")
    ]
