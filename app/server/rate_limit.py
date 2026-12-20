"""Research rate limiting (ADR-010).

Two fixed-window rules guard the quota that each research run spends:

- per client: runs per hour from one client address (an IPv6 /64 counts as one address),
  stored pseudonymized as a SHA-256 hash;
- global: runs per day across all clients. This bounds the total spend even when a client
  rotates or spoofs its address.

Counters live in PostgreSQL when DATABASE_URL is configured, sharing the checkpointer's pool,
so the limits hold across serverless instances; otherwise in process memory (local runs).
"""
import hashlib
import ipaddress
import logging
import math
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Dict, Iterator, Optional, Protocol, Tuple

from app import settings
from app.memory.checkpoint import get_postgres_pool

logger = logging.getLogger(__name__)

HOUR_SECONDS = 3600
DAY_SECONDS = 86400
DEFAULT_LIMIT_PER_CLIENT_PER_HOUR = 20
DEFAULT_LIMIT_PER_DAY = 500

SCOPE_CLIENT = "client"
SCOPE_GLOBAL = "global"
GLOBAL_BUCKET = "global"
CLIENT_BUCKET_PREFIX = "client:"
# One IPv6 client typically controls a whole /64.
IPV6_CLIENT_PREFIX_LENGTH = 64
# Max wait for a pooled connection per check: well under the checkpointer's 8s, since the
# check runs inside the request's time budget (ADR-010).
POOL_WAIT_SECONDS = 3.0

# Expired windows are deleted at most this often per instance; they also hold client hashes,
# so this bounds how long a hash is retained (window length + interval).
CLEANUP_INTERVAL_SECONDS = 3600.0

RATE_LIMIT_TABLE = "research_rate_limits"
_CREATE_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS {RATE_LIMIT_TABLE} (
    bucket TEXT NOT NULL,
    window_start BIGINT NOT NULL,
    hits INTEGER NOT NULL,
    PRIMARY KEY (bucket, window_start)
)"""
# One atomic statement: concurrent instances never lose an increment.
_INCREMENT_SQL = f"""
INSERT INTO {RATE_LIMIT_TABLE} (bucket, window_start, hits) VALUES (%s, %s, 1)
ON CONFLICT (bucket, window_start) DO UPDATE SET hits = {RATE_LIMIT_TABLE}.hits + 1
RETURNING hits"""
_COUNT_SQL = f"SELECT hits FROM {RATE_LIMIT_TABLE} WHERE bucket = %s AND window_start = %s"
_DELETE_EXPIRED_SQL = f"DELETE FROM {RATE_LIMIT_TABLE} WHERE window_start < %s"


class RateLimitUnavailableError(RuntimeError):
    """The rate limit counters cannot be read or written; requests are refused, not let through."""


@dataclass(frozen=True)
class RateLimitRule:
    limit: int  # 0 disables the rule
    window_seconds: int

    @property
    def enabled(self) -> bool:
        return self.limit > 0


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0
    scope: Optional[str] = None  # which rule denied the request


class RateLimitSession(Protocol):
    """The counter operations of one check, run on one database connection."""

    def count(self, bucket: str, window_start: int) -> int:
        """The window's total so far, without adding to it."""

    def increment(self, bucket: str, window_start: int) -> int:
        """Adds one hit to the bucket's window and returns the window's total."""

    def delete_expired(self, before: int) -> None:
        """Deletes every window that started before `before`."""


class RateLimitStore(Protocol):
    def session(self) -> ContextManager[RateLimitSession]:
        """Raises RateLimitUnavailableError when the counters cannot be reached."""


class MemoryRateLimitStore:
    """Counters in process memory: each process (and serverless instance) counts on its own."""

    def __init__(self) -> None:
        self.counts: Dict[Tuple[str, int], int] = {}
        self._lock = threading.Lock()

    @contextmanager
    def session(self) -> Iterator["MemoryRateLimitStore"]:
        yield self

    def count(self, bucket: str, window_start: int) -> int:
        with self._lock:
            return self.counts.get((bucket, window_start), 0)

    def increment(self, bucket: str, window_start: int) -> int:
        with self._lock:
            key = (bucket, window_start)
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    def delete_expired(self, before: int) -> None:
        with self._lock:
            for key in [key for key in self.counts if key[1] < before]:
                del self.counts[key]


def _storage_unavailable(exc: BaseException) -> RateLimitUnavailableError:
    # The driver's message can echo the host or DSN: log and report the type only.
    logger.error("Rate limit storage unavailable (%s)", type(exc).__name__)
    return RateLimitUnavailableError(f"Rate limit storage unavailable ({type(exc).__name__}).")


class _PostgresRateLimitSession:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def count(self, bucket: str, window_start: int) -> int:
        row = self._run(_COUNT_SQL, (bucket, window_start)).fetchone()
        return int(row["hits"]) if row else 0

    def increment(self, bucket: str, window_start: int) -> int:
        return int(self._run(_INCREMENT_SQL, (bucket, window_start)).fetchone()["hits"])

    def delete_expired(self, before: int) -> None:
        self._run(_DELETE_EXPIRED_SQL, (before,))

    def _run(self, sql: str, params: tuple) -> Any:
        import psycopg

        try:
            return self._conn.execute(sql, params)
        except psycopg.Error as exc:
            raise _storage_unavailable(exc) from None


class PostgresRateLimitStore:
    """Counters shared by every instance through the checkpoint database.

    Each check holds one pooled connection, waiting at most POOL_WAIT_SECONDS for it, so a
    starved pool costs the request little of its time budget (ADR-010).
    """

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self._table_ready = False

    @contextmanager
    def session(self) -> Iterator[_PostgresRateLimitSession]:
        import psycopg

        try:
            with self.pool.connection(timeout=POOL_WAIT_SECONDS) as conn:
                self._ensure_table(conn)
                yield _PostgresRateLimitSession(conn)
        except psycopg.Error as exc:
            raise _storage_unavailable(exc) from None

    def _ensure_table(self, conn: Any) -> None:
        import psycopg

        if self._table_ready:
            return
        try:
            conn.execute(_CREATE_TABLE_SQL)
        except (psycopg.errors.UniqueViolation, psycopg.errors.DuplicateTable):
            # Another instance created it at the same moment (IF NOT EXISTS is not race-free).
            pass
        # Concurrent first checks may each run the idempotent CREATE; no lock is held over I/O.
        self._table_ready = True


def normalize_client_address(address: str) -> str:
    """Groups the addresses one client controls: an IPv6 /64, or the IPv4 inside a mapped address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/{IPV6_CLIENT_PREFIX_LENGTH}", strict=False).network_address)
    return str(ip)


class RateLimiter:
    def __init__(
        self,
        store: RateLimitStore,
        per_client: RateLimitRule,
        global_limit: RateLimitRule,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.per_client = per_client
        self.global_limit = global_limit
        self._clock = clock
        self._next_cleanup = 0.0
        self._cleanup_lock = threading.Lock()

    def check(self, client_address: str) -> RateLimitDecision:
        """Counts one research run for the client and decides whether it may start.

        Once the global budget is spent, the run is denied before anything is written, so
        rotating addresses cannot grow the counters. The global rule is only counted once the
        client rule allows the run, so a client over its own limit cannot spend everyone's
        daily budget. Raises RateLimitUnavailableError when the counters cannot be used.
        """
        now = self._clock()
        client_bucket = CLIENT_BUCKET_PREFIX + hashlib.sha256(
            normalize_client_address(client_address).encode("utf-8")
        ).hexdigest()
        with self.store.session() as session:
            self._delete_expired_windows(session, now)
            if self.global_limit.enabled:
                window_start = self._window_start(self.global_limit, now)
                if session.count(GLOBAL_BUCKET, window_start) >= self.global_limit.limit:
                    return self._deny(SCOPE_GLOBAL, self.global_limit, window_start, now)
            for scope, bucket, rule in (
                (SCOPE_CLIENT, client_bucket, self.per_client),
                (SCOPE_GLOBAL, GLOBAL_BUCKET, self.global_limit),
            ):
                if not rule.enabled:
                    continue
                window_start = self._window_start(rule, now)
                if session.increment(bucket, window_start) > rule.limit:
                    return self._deny(scope, rule, window_start, now)
        return RateLimitDecision(allowed=True)

    @staticmethod
    def _window_start(rule: RateLimitRule, now: float) -> int:
        return int(now // rule.window_seconds * rule.window_seconds)

    @staticmethod
    def _deny(scope: str, rule: RateLimitRule, window_start: int, now: float) -> RateLimitDecision:
        retry_after = max(1, math.ceil(window_start + rule.window_seconds - now))
        return RateLimitDecision(allowed=False, retry_after_seconds=retry_after, scope=scope)

    def _delete_expired_windows(self, session: RateLimitSession, now: float) -> None:
        """Best effort: a failed cleanup never fails the check, and runs again on the next one."""
        with self._cleanup_lock:
            if now < self._next_cleanup:
                return
            self._next_cleanup = now + CLEANUP_INTERVAL_SECONDS
        longest_window = max(self.per_client.window_seconds, self.global_limit.window_seconds)
        try:
            session.delete_expired(before=int(now - longest_window))
        except RateLimitUnavailableError:
            logger.warning("Expired rate limit windows were not deleted; retrying on the next check")
            with self._cleanup_lock:
                self._next_cleanup = 0.0


def create_rate_limiter() -> RateLimiter:
    """Builds the limiter from settings, on the checkpoint database when one is configured.

    Raises CheckpointerUnavailableError when DATABASE_URL is set but unreachable.
    FALLBACK: counts in process memory when DATABASE_URL is absent (local runs only: on Vercel
    the API refuses research without DATABASE_URL before the limiter is consulted).
    """
    pool = get_postgres_pool()
    store: RateLimitStore = PostgresRateLimitStore(pool) if pool is not None else MemoryRateLimitStore()
    return RateLimiter(
        store,
        per_client=RateLimitRule(
            settings.get_int_setting(settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, DEFAULT_LIMIT_PER_CLIENT_PER_HOUR),
            HOUR_SECONDS,
        ),
        global_limit=RateLimitRule(
            settings.get_int_setting(settings.RESEARCH_LIMIT_PER_DAY, DEFAULT_LIMIT_PER_DAY),
            DAY_SECONDS,
        ),
    )
