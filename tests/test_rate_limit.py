"""Research rate limiting (ADR-010): per-client and global fixed-window limits."""
import os
import threading
import uuid

import pytest

from app import settings
from app.server import rate_limit
from app.server.rate_limit import (
    DAY_SECONDS,
    HOUR_SECONDS,
    MemoryRateLimitStore,
    PostgresRateLimitStore,
    RateLimiter,
    RateLimitRule,
    RateLimitUnavailableError,
)

# Opt-in: a disposable PostgreSQL database for the real-SQL tests, e.g.
# docker run --rm -d -p 55432:5432 -e POSTGRES_PASSWORD=test postgres:16-alpine
# TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")


class _Clock:
    def __init__(self, now: float = 10 * DAY_SECONDS):
        self.now = now

    def __call__(self) -> float:
        return self.now


def _limiter(per_client=3, per_day=0, clock=None, store=None):
    return RateLimiter(
        store or MemoryRateLimitStore(),
        per_client=RateLimitRule(per_client, HOUR_SECONDS),
        global_limit=RateLimitRule(per_day, DAY_SECONDS),
        clock=clock or _Clock(),
    )


def test_client_is_denied_after_its_limit_until_the_window_ends():
    clock = _Clock(10 * DAY_SECONDS + 600)  # 10 minutes into an hour window
    limiter = _limiter(per_client=2, clock=clock)

    decisions = [limiter.check("203.0.113.7") for _ in range(3)]

    assert [d.allowed for d in decisions] == [True, True, False]
    assert decisions[2].scope == rate_limit.SCOPE_CLIENT
    assert decisions[2].retry_after_seconds == HOUR_SECONDS - 600

    clock.now += HOUR_SECONDS - 600
    assert limiter.check("203.0.113.7").allowed, "a new window starts a new count"


def test_clients_are_limited_independently():
    limiter = _limiter(per_client=1)

    assert limiter.check("203.0.113.7").allowed
    assert not limiter.check("203.0.113.7").allowed
    assert limiter.check("198.51.100.4").allowed


def test_global_limit_caps_all_clients_together():
    limiter = _limiter(per_client=10, per_day=2)

    assert limiter.check("203.0.113.1").allowed
    assert limiter.check("203.0.113.2").allowed
    denied = limiter.check("203.0.113.3")

    assert not denied.allowed and denied.scope == rate_limit.SCOPE_GLOBAL
    assert 0 < denied.retry_after_seconds <= DAY_SECONDS


def test_requests_denied_per_client_do_not_spend_the_global_budget():
    """One abusive client must not be able to lock everyone out by exhausting the daily cap."""
    limiter = _limiter(per_client=1, per_day=2)

    limiter.check("203.0.113.66")
    for _ in range(5):
        assert not limiter.check("203.0.113.66").allowed

    assert limiter.check("198.51.100.4").allowed


def test_zero_disables_a_rule():
    limiter = _limiter(per_client=0, per_day=0)
    assert all(limiter.check("203.0.113.7").allowed for _ in range(50))


def test_store_never_sees_raw_client_addresses():
    store = MemoryRateLimitStore()
    _limiter(store=store).check("203.0.113.7")

    buckets = {bucket for bucket, _ in store.counts}
    assert buckets and not any("203.0.113.7" in b for b in buckets)


def test_expired_windows_are_deleted():
    clock = _Clock()
    store = MemoryRateLimitStore()
    limiter = _limiter(per_client=5, per_day=5, clock=clock, store=store)
    limiter.check("203.0.113.7")

    clock.now += 2 * DAY_SECONDS
    limiter.check("198.51.100.4")

    assert {window for _, window in store.counts} == {
        int(clock.now // HOUR_SECONDS * HOUR_SECONDS),
        int(clock.now // DAY_SECONDS * DAY_SECONDS),
    }


class _FailingConnection:
    def __enter__(self):
        import psycopg
        raise psycopg.OperationalError("connection to server at db.example.com failed: password s3cr3t rejected")

    def __exit__(self, *exc):
        return False


class _FailingPool:
    def connection(self, timeout=None):
        self.timeout = timeout
        return _FailingConnection()


def test_postgres_store_failure_is_reported_without_connection_details(caplog):
    store = PostgresRateLimitStore(_FailingPool())

    with pytest.raises(RateLimitUnavailableError) as exc_info:
        _limiter(store=store).check("203.0.113.7")

    for text in (str(exc_info.value), caplog.text):
        assert "s3cr3t" not in text and "db.example.com" not in text
    assert exc_info.value.__cause__ is None and exc_info.value.__suppress_context__


def test_postgres_store_waits_briefly_for_a_connection():
    """The check runs before the research run; a starved pool must not eat the function's time budget."""
    pool = _FailingPool()
    with pytest.raises(RateLimitUnavailableError):
        _limiter(store=PostgresRateLimitStore(pool)).check("203.0.113.7")

    assert pool.timeout == rate_limit.POOL_WAIT_SECONDS
    assert rate_limit.POOL_WAIT_SECONDS <= 3


class _CleanupFailingStore(MemoryRateLimitStore):
    def __init__(self):
        super().__init__()
        self.cleanup_attempts = 0

    def delete_expired(self, before):
        self.cleanup_attempts += 1
        raise RateLimitUnavailableError("Rate limit storage unavailable (QueryCanceled).")


def test_failed_cleanup_does_not_fail_the_check_and_is_retried():
    store = _CleanupFailingStore()
    limiter = _limiter(store=store)

    assert limiter.check("203.0.113.7").allowed
    assert limiter.check("203.0.113.7").allowed
    assert store.cleanup_attempts == 2, "a failed cleanup must be retried, not postponed an hour"


def test_requests_over_the_global_limit_write_nothing():
    """Once the daily cap is spent, rotating addresses must not grow the counter table."""
    store = MemoryRateLimitStore()
    limiter = _limiter(per_client=10, per_day=1, store=store)
    limiter.check("203.0.113.1")
    rows = dict(store.counts)

    denials = [limiter.check(f"198.51.100.{i}") for i in range(20)]

    assert all(not d.allowed and d.scope == rate_limit.SCOPE_GLOBAL for d in denials)
    assert store.counts == rows


def test_global_denial_does_not_spend_the_clients_allowance():
    store = MemoryRateLimitStore()
    limiter = _limiter(per_client=1, per_day=1, store=store)
    limiter.check("203.0.113.1")

    assert not limiter.check("198.51.100.4").allowed

    client_rows = [key for key in store.counts if key[0].startswith(rate_limit.CLIENT_BUCKET_PREFIX)]
    assert len(client_rows) == 1, "the globally denied client was never counted"


@pytest.mark.parametrize("first, second, shared", [
    ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True),   # same /64
    ("2001:db8:1:2::1", "2001:db8:1:3::1", False),       # different /64
    ("::ffff:203.0.113.7", "203.0.113.7", True),         # IPv4-mapped IPv6
    ("203.0.113.7", "203.0.113.8", False),
])
def test_ipv6_clients_are_limited_per_64_prefix(first, second, shared):
    limiter = _limiter(per_client=1)
    limiter.check(first)
    assert limiter.check(second).allowed is not shared


def test_memory_store_counts_concurrent_increments_exactly():
    store = MemoryRateLimitStore()
    barrier = threading.Barrier(8)

    def hit():
        barrier.wait()
        for _ in range(100):
            with store.session() as session:
                session.increment("global", 0)

    threads = [threading.Thread(target=hit) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert store.counts[("global", 0)] == 800


def test_create_rate_limiter_uses_memory_without_a_database_and_reads_limits(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_postgres_pool", lambda: None)
    monkeypatch.setenv(settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, "7")
    monkeypatch.setenv(settings.RESEARCH_LIMIT_PER_DAY, "70")

    limiter = rate_limit.create_rate_limiter()

    assert isinstance(limiter.store, MemoryRateLimitStore)
    assert limiter.per_client == RateLimitRule(7, HOUR_SECONDS)
    assert limiter.global_limit == RateLimitRule(70, DAY_SECONDS)


def test_create_rate_limiter_defaults(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_postgres_pool", lambda: None)

    limiter = rate_limit.create_rate_limiter()

    assert limiter.per_client.limit == rate_limit.DEFAULT_LIMIT_PER_CLIENT_PER_HOUR
    assert limiter.global_limit.limit == rate_limit.DEFAULT_LIMIT_PER_DAY


def test_create_rate_limiter_shares_the_checkpoint_database_when_configured(monkeypatch):
    pool = object()
    monkeypatch.setattr(rate_limit, "get_postgres_pool", lambda: pool)

    limiter = rate_limit.create_rate_limiter()

    assert isinstance(limiter.store, PostgresRateLimitStore) and limiter.store.pool is pool


# --- Real PostgreSQL (opt-in) -------------------------------------------------------------

@pytest.fixture
def postgres_pool():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    from app.memory.checkpoint import POSTGRES_CONNECTION_KWARGS

    pool = ConnectionPool(
        TEST_DATABASE_URL, min_size=1, max_size=8, open=True,
        kwargs={**POSTGRES_CONNECTION_KWARGS, "row_factory": dict_row},
    )
    try:
        yield pool
    finally:
        with pool.connection() as conn:
            conn.execute(f"DROP TABLE IF EXISTS {rate_limit.RATE_LIMIT_TABLE}")
        pool.close()


def test_postgres_store_counts_atomically_across_instances(postgres_pool):
    """Two stores stand in for two serverless instances sharing one database."""
    stores = [PostgresRateLimitStore(postgres_pool), PostgresRateLimitStore(postgres_pool)]
    bucket = f"client:{uuid.uuid4().hex}"
    barrier = threading.Barrier(8)

    def hit(store):
        barrier.wait()
        for _ in range(5):
            with store.session() as session:
                session.increment(bucket, 3600)

    threads = [threading.Thread(target=hit, args=(stores[i % 2],)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    with stores[0].session() as session:
        assert session.count(bucket, 3600) == 40
        assert session.increment(bucket, 3600) == 41
        assert session.count("client:never-seen", 3600) == 0


def test_postgres_store_deletes_expired_windows(postgres_pool):
    with PostgresRateLimitStore(postgres_pool).session() as session:
        session.increment("global", 0)
        session.increment("global", DAY_SECONDS)

        session.delete_expired(before=DAY_SECONDS)

        assert session.count("global", 0) == 0, "the expired window was deleted"
        assert session.count("global", DAY_SECONDS) == 1


def test_limiter_end_to_end_on_postgres(postgres_pool):
    limiter = _limiter(per_client=2, per_day=3, store=PostgresRateLimitStore(postgres_pool))

    assert [limiter.check("203.0.113.7").allowed for _ in range(3)] == [True, True, False]
    assert limiter.check("198.51.100.4").allowed
    assert not limiter.check("198.51.100.5").allowed, "global cap of 3 reached"
