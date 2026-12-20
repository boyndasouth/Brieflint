import pytest

from brieflint.cache import NEGATIVE_TTL_S, SQLiteCache
from brieflint.ratelimit import Budget, BudgetExhausted, LimitConfig, SlidingWindow


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


# --- token buckets ---------------------------------------------------------------------


def test_window_frees_units_when_they_expire():
    clock = FakeClock()
    w = SlidingWindow(60, 60, clock)
    w.take(40)
    clock.t += 20
    w.take(20)
    assert w.wait_time(30) == pytest.approx(40)  # the first 40 expire at t+60
    clock.t += 40
    assert w.wait_time(30) == 0


def test_window_rejects_more_than_limit():
    assert SlidingWindow(5, 60, FakeClock()).wait_time(6) == float("inf")


async def test_budget_never_exceeds_any_rolling_window():
    # Regression: continuously refilling token buckets allowed 9 requests in a rolling minute
    # (limit 5) and 60 in an hour (limit 50); CourtListener enforces rolling windows.
    clock = FakeClock()
    budget = Budget(LimitConfig(), clock=clock, sleep=clock.sleep, max_wait_s=4000)
    times: list[float] = []
    for _ in range(60):
        await budget.acquire_lookup(3)
        times.append(clock.t)

    def most_in(window: float) -> int:
        return max(sum(1 for u in times if t <= u < t + window) for t in times)

    assert most_in(60) <= 5
    assert most_in(3600) <= 50


def test_limits_come_from_env(monkeypatch):
    monkeypatch.setenv("CL_LIMIT_PER_MINUTE", "7")
    monkeypatch.setenv("CL_LIMIT_PER_DAY", "500")
    monkeypatch.setenv("CL_CITATIONS_PER_MINUTE", "40")
    monkeypatch.delenv("CL_LIMIT_PER_HOUR", raising=False)
    cfg = LimitConfig.from_env()
    assert (cfg.per_minute, cfg.per_hour, cfg.per_day, cfg.citations_per_minute) == (
        7,
        50,
        500,
        40,
    )


async def test_budget_waits_for_minute_refill():
    clock = FakeClock()
    budget = Budget(LimitConfig(), clock=clock, sleep=clock.sleep)
    await budget.acquire_lookup(60)
    await budget.acquire_lookup(60)  # citations bucket empty: waits ~60 s
    assert clock.slept and clock.slept[-1] == pytest.approx(60)


async def test_budget_exhausted_when_day_limit_used():
    clock = FakeClock()
    budget = Budget(LimitConfig(per_day=2), clock=clock, sleep=clock.sleep)
    await budget.acquire_lookup(1)
    await budget.acquire_lookup(1)
    with pytest.raises(BudgetExhausted):
        await budget.acquire_lookup(1)


def test_chunk_size_fits_citation_throttle():
    assert Budget(LimitConfig()).max_citations_per_request == 60
    assert Budget(LimitConfig(citations_per_minute=500)).max_citations_per_request == 250


def test_sync_from_usage_rows():
    budget = Budget(LimitConfig(), clock=FakeClock())
    budget.sync_from_usage(
        [
            {"scope": "user", "window_seconds": 86400, "remaining": 3},
            {"scope": "citations", "window_seconds": 60, "remaining": 10},
            {"scope": "api_usage", "window_seconds": 3600, "remaining": 1},
        ]
    )
    assert budget.remaining_requests() == 3
    assert budget.citations.remaining() == 10


def test_sync_lowers_usage_when_the_servers_count_drops():
    # D37: the server's rolling window let old requests go; the local window must follow.
    clock = FakeClock()
    w = SlidingWindow(125, 86400, clock)
    w.set_remaining(54)  # server: 71 used
    w.take(10)
    clock.t += 3 * 3600
    w.set_remaining(87)  # server: 38 used now
    assert w.remaining() == 87
    w.set_remaining(80)  # server counts more again: the extra is added
    assert w.remaining() == 80


def test_sync_drops_oldest_events_first():
    clock = FakeClock()
    w = SlidingWindow(10, 3600, clock)
    w.take(3)
    clock.t += 100
    w.take(2)
    w.set_remaining(8)  # server: 2 used, i.e. only the newest event
    assert [n for _, n in w._events] == [2]
    clock.t += 3601  # the newest event (taken at +100) expires an hour later
    assert w.remaining() == 10


async def test_long_running_server_is_never_refused_while_the_server_has_room():
    # Regression (D36/D37): a process syncing every 10 minutes for 30 hours, started while
    # earlier processes' requests were still in the server's rolling day count. Before D37
    # the first sync stored that usage as one lump stamped "now" and kept it for 24 h, so the
    # process was refused while the server had room. The fake server keeps a true rolling
    # 24 h window of 125.
    clock = FakeClock()
    clock.t = 100_000.0
    cfg = LimitConfig()
    budget = Budget(cfg, clock=clock, sleep=clock.sleep, max_wait_s=600)
    # 100 requests made by earlier processes over the 20 hours before this one started.
    sent: list[float] = [clock.t - 20 * 3600 + i * 720 for i in range(100)]
    start = clock.t

    def server_rows() -> list[dict]:
        out = []
        for window, limit in ((60, cfg.per_minute), (3600, cfg.per_hour), (86400, cfg.per_day)):
            used = sum(1 for t in sent if t > clock.t - window)
            out.append({"scope": "user", "window_seconds": window, "remaining": limit - used})
        return out

    def day_remaining() -> int:
        return cfg.per_day - sum(1 for t in sent if t > clock.t - 86400)

    refused_with_room = 0
    for _ in range(30 * 6):  # every 10 minutes for 30 hours
        budget.sync_from_usage(server_rows())
        for _ in range(3):  # demand: up to 3 requests per 10 minutes
            room = day_remaining()
            try:
                budget.settle(await budget.acquire_request())
            except BudgetExhausted:
                refused_with_room += room > 0
                break
            sent.append(clock.t)
        clock.t += 600
    assert refused_with_room == 0
    assert max(sum(1 for u in sent if t <= u < t + 86400) for t in sent) <= cfg.per_day
    assert sum(1 for t in sent if t >= start) > cfg.per_day  # it kept working past a day


def test_block_after_429():
    clock = FakeClock()
    budget = Budget(LimitConfig(), clock=clock)
    budget.block(30)
    assert budget._wait_for(1) == pytest.approx(30)


# --- cache -------------------------------------------------------------------------------


async def test_cache_round_trip_keeps_only_public_cluster_fields():
    cache = SQLiteCache(":memory:")
    cluster = {"id": 7, "case_name": "A v. B", "date_filed": "2001-01-01", "sub_opinions": ["x"]}
    await cache.put_lookup("1 F.3d 1", 200, [cluster], "")
    got = await cache.get_lookups(["1 F.3d 1", "2 F.3d 2"])
    assert list(got) == ["1 F.3d 1"]
    assert got["1 F.3d 1"].clusters == [
        {"id": 7, "case_name": "A v. B", "date_filed": "2001-01-01"}
    ]
    await cache.close()


async def test_cache_schema_has_no_document_text_column():
    cache = SQLiteCache(":memory:")
    cols = [r[1] for r in cache._conn.execute("PRAGMA table_info(citation_lookup)")]
    assert cols == ["citation", "status", "clusters", "error_message", "fetched_at"]
    # D13: opinion text (public court data) keyed by cluster ID, nothing from the document.
    cols = [r[1] for r in cache._conn.execute("PRAGMA table_info(opinion_text)")]
    assert cols == ["cluster_id", "opinions", "fetched_at"]
    await cache.close()


async def test_negative_results_expire_found_results_do_not():
    clock = FakeClock()
    cache = SQLiteCache(":memory:", clock=clock)
    await cache.put_lookup("1 F.3d 1", 404, [], "Citation not found")
    await cache.put_lookup("2 F.3d 2", 200, [{"id": 1}], "")
    clock.t += NEGATIVE_TTL_S + 1
    assert list(await cache.get_lookups(["1 F.3d 1", "2 F.3d 2"])) == ["2 F.3d 2"]
    await cache.close()
