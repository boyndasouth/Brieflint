"""Opinion fetch and text cleanup (DECISIONS D13). Recorded responses only."""

import httpx
import pytest
import respx
from conftest import OPINIONS_URL, mock_recorded_opinions, recorded_opinions

from brieflint.cache import SQLiteCache
from brieflint.courtlistener import OPINION_FIELDS, CourtListener
from brieflint.opinion_text import (
    OpinionText,
    choose_text,
    clean_markup,
    clean_plain,
    from_slim,
    load_opinions,
    ordered,
    slim_row,
)
from brieflint.ratelimit import Budget, LimitConfig

MUHAMMAD, STOREY, COOTER = 8441479, 783938, 112457


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += s


def make_cl(config: LimitConfig | None = None, max_wait_s: float = 75.0) -> CourtListener:
    clock = Clock()
    budget = Budget(config or LimitConfig(), clock=clock, sleep=clock.sleep, max_wait_s=max_wait_s)
    return CourtListener("t", budget, client=httpx.AsyncClient(), sleep=clock.sleep)


# --- cleanup ----------------------------------------------------------------------------


def test_star_pages_and_footnote_marks_are_removed_mid_word():
    raw = (
        "<p>DHR found the com<page-number citation-index='1' label='107'>*107</page-number>plaint"
        " without merit.<footnotemark>1</footnotemark> Next</p>"
        '<p>acquired <span class="star-pagination" label="373"> *373 </span> rights'
        '<a class="footnote" href="#fn1" id="fn1_ref"> 1 </a> here<sup>[*]</sup>.</p>'
    )
    assert clean_markup(raw) == "DHR found the complaint without merit. Next\nacquired rights here."


def test_footnote_bodies_are_kept():
    raw = '<p>Body.</p><footnote label="1"><p>. Footnote text.</p></footnote>'
    assert "Footnote text." in clean_markup(raw)


def test_plain_text_star_markers():
    assert clean_plain("held that [*12] the rule *13 applies") == "held that the rule applies"


def test_text_field_order_prefers_html_with_citations():
    row = {"plain_text": "p", "html": "<p>h</p>", "html_with_citations": "<p>w</p>"}
    assert choose_text(row) == ("html_with_citations", "<p>w</p>")
    assert choose_text({"plain_text": "  ", "xml_harvard": "<p>x</p>"}) == (
        "xml_harvard",
        "<p>x</p>",
    )
    assert choose_text({"html": ""}) is None


def test_recorded_opinion_cleans_without_markers():
    row = recorded_opinions(MUHAMMAD)["json"]["results"][0]
    op = from_slim(MUHAMMAD, slim_row(row))
    assert op is not None and op.source_field == "html_with_citations"
    assert "complaint without merit" in op.text
    assert "*107" not in op.text and "<" not in op.text


def _op(type_: str, oid: int) -> OpinionText:
    return OpinionText(oid, 1, type_, "", "html", "x")


def test_order_typed_majority_then_minority_then_combined():
    ops = [_op("010combined", 1), _op("035concurrenceinpart", 2), _op("020lead", 3)]
    assert [o.opinion_id for o in ordered(ops)] == [3, 2, 1]
    # No typed majority: the combined opinion is the majority text and goes first.
    ops = [_op("040dissent", 4), _op("010combined", 5)]
    assert [o.opinion_id for o in ordered(ops)] == [5, 4]


def test_roles_and_labels():
    assert _op("040dissent", 1).role == "dissent"
    assert _op("035concurrenceinpart", 1).role == "concurrence"
    assert _op("015unamimous", 1).role == "majority"
    assert _op("020lead", 1).label == "lead"


# --- client + loader --------------------------------------------------------------------


async def test_fetch_is_one_request_per_case_with_field_selection():
    cl = make_cl()
    with respx.mock as router:
        route = mock_recorded_opinions(router)
        rows = await cl.fetch_opinions(COOTER)
    assert len(rows) == 3 and route.call_count == 1
    params = route.calls[0].request.url.params
    assert params["cluster"] == str(COOTER)
    assert params["fields"] == ",".join(OPINION_FIELDS)
    # Spends the `user` windows only, not the per-minute citation throttle.
    assert cl.budget.user["minute"].used() == 1 and cl.budget.citations.used() == 0
    await cl.aclose()


async def test_fetch_retries_after_429():
    cl = make_cl()
    body = recorded_opinions(MUHAMMAD)["json"]
    with respx.mock as router:
        route = router.get(OPINIONS_URL).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "3"}),
                httpx.Response(200, json=body),
            ]
        )
        rows = await cl.fetch_opinions(MUHAMMAD)
    assert route.call_count == 2 and len(rows) == 1 and cl.throttled == 1
    await cl.aclose()


async def test_loader_caches_forever_and_dedupes():
    cache = SQLiteCache()
    cl = make_cl()
    with respx.mock as router:
        route = mock_recorded_opinions(router)
        loads, stats = await load_opinions(
            [MUHAMMAD, STOREY, MUHAMMAD], cl=cl, cache=cache, max_fetches=10
        )
        assert route.call_count == 2 and stats.requests == 2
        assert loads[MUHAMMAD].status == "ok" and loads[STOREY].status == "ok"
        again, stats2 = await load_opinions([MUHAMMAD, STOREY], cl=cl, cache=cache, max_fetches=10)
        assert route.call_count == 2 and stats2.cache_hits == 2
    assert again[STOREY].from_cache
    assert again[STOREY].opinions[0].text == loads[STOREY].opinions[0].text
    await cl.aclose()


async def test_loader_cap_in_document_order():
    cl = make_cl()
    with respx.mock as router:
        mock_recorded_opinions(router)
        loads, stats = await load_opinions(
            [STOREY, MUHAMMAD, COOTER], cl=cl, cache=SQLiteCache(), max_fetches=1
        )
    assert [loads[c].status for c in (STOREY, MUHAMMAD, COOTER)] == ["ok", "cap", "cap"]
    assert stats.over_cap == 2 and stats.requests == 1
    await cl.aclose()


async def test_loader_budget_exhausted_degrades_the_rest():
    cl = make_cl(LimitConfig(per_minute=1, per_hour=1, per_day=1), max_wait_s=5)
    with respx.mock as router:
        route = mock_recorded_opinions(router)
        loads, stats = await load_opinions(
            [STOREY, MUHAMMAD, COOTER], cl=cl, cache=SQLiteCache(), max_fetches=10
        )
    assert [loads[c].status for c in (STOREY, MUHAMMAD, COOTER)] == ["ok", "budget", "budget"]
    assert route.call_count == 1 and stats.requests == 1  # the refused one wasn't sent
    await cl.aclose()


async def test_loader_without_token_fetches_nothing():
    loads, stats = await load_opinions([STOREY], cl=None, cache=SQLiteCache(), max_fetches=10)
    assert loads[STOREY].status == "not_configured" and stats.requests == 0


@pytest.mark.parametrize("status", [404, 500])
async def test_loader_error_is_not_cached(status):
    cl = make_cl()
    cl.max_attempts = 1
    cache = SQLiteCache()
    with respx.mock as router:
        router.get(OPINIONS_URL).mock(return_value=httpx.Response(status))
        loads, _ = await load_opinions([STOREY], cl=cl, cache=cache, max_fetches=10)
    assert loads[STOREY].status == "error"
    assert await cache.get_opinions([STOREY]) == {}
    await cl.aclose()
