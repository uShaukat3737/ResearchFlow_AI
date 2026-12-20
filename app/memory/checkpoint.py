import atexit
import logging
import threading
from typing import TYPE_CHECKING, Dict, Optional, Union

from langgraph.checkpoint.memory import MemorySaver

from app import settings

if TYPE_CHECKING:
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg_pool import ConnectionPool

DATABASE_URL_ENV = settings.DATABASE_URL

# Serverless instances each hold their own pool, so keep it small to stay under
# the database's connection limit when many instances run concurrently.
POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 2
POOL_CONNECT_TIMEOUT_SECONDS = 10.0
# Max wait for a pooled connection during a request; must fit within a function's time budget.
POOL_GETCONN_TIMEOUT_SECONDS = 8.0
# Retire idle connections before Neon's ~5 min auto-suspend closes them server-side.
POOL_MAX_IDLE_SECONDS = 240.0

# Required by PostgresSaver (autocommit, plus row_factory=dict_row added at pool creation).
# prepare_threshold=None disables server-side prepared statements, which transaction-mode
# poolers (PgBouncer, as used by Neon/Supabase pooled URLs) do not support.
# connect_timeout and TCP keepalives make connections that died while a serverless
# instance was frozen fail fast instead of hanging until the OS TCP timeout.
POSTGRES_CONNECTION_KWARGS = {
    "autocommit": True,
    "prepare_threshold": None,
    "connect_timeout": 5,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}

logger = logging.getLogger(__name__)

# One pooled saver per process per DATABASE_URL (ADR-007), so repeated graph builds reuse it.
_postgres_checkpointers: Dict[str, "PostgresSaver"] = {}
_postgres_checkpointers_lock = threading.Lock()


class CheckpointerUnavailableError(RuntimeError):
    """Durable checkpointing is required but the checkpoint database cannot be used."""


def _get_database_url() -> Optional[str]:
    """Returns DATABASE_URL, or None when absent or a placeholder (same rule as API keys)."""
    return settings.get_setting(DATABASE_URL_ENV)


def _create_postgres_checkpointer(db_url: str) -> "PostgresSaver":
    # Imported lazily: offline runs and tests never load the Postgres driver (ADR-007).
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        db_url,
        min_size=POOL_MIN_SIZE,
        max_size=POOL_MAX_SIZE,
        timeout=POOL_GETCONN_TIMEOUT_SECONDS,
        max_idle=POOL_MAX_IDLE_SECONDS,
        kwargs={**POSTGRES_CONNECTION_KWARGS, "row_factory": dict_row},
        check=ConnectionPool.check_connection,
        open=True,
    )
    try:
        pool.wait(timeout=POOL_CONNECT_TIMEOUT_SECONDS)
        saver = PostgresSaver(pool)
        saver.setup()
    except psycopg.Error as exc:
        pool.close()
        # The driver's message can echo the host or DSN; never surface DATABASE_URL contents.
        logger.error("Checkpoint database unavailable (%s)", type(exc).__name__)
        raise CheckpointerUnavailableError(
            f"Could not connect to the checkpoint database configured in {DATABASE_URL_ENV} "
            f"({type(exc).__name__}). Conversation state cannot be persisted."
        ) from None
    except BaseException:
        # Unexpected (programming) errors propagate unchanged, but the pool's workers must stop.
        pool.close()
        raise
    atexit.register(pool.close)
    return saver


def _get_postgres_checkpointer(db_url: str) -> "PostgresSaver":
    # The lock keeps concurrent first requests from each opening a pool. Failures are not
    # cached, so a later call retries after a transient outage.
    with _postgres_checkpointers_lock:
        saver = _postgres_checkpointers.get(db_url)
        if saver is None:
            saver = _create_postgres_checkpointer(db_url)
            _postgres_checkpointers[db_url] = saver
        return saver


def get_postgres_pool() -> Optional["ConnectionPool"]:
    """The pool of the durable checkpointer, or None when DATABASE_URL is not configured.

    Shared with the research rate limiter (ADR-010), so it adds no connections per instance.
    Raises CheckpointerUnavailableError like get_checkpointer() when the database is unreachable.
    """
    db_url = _get_database_url()
    if db_url is None:
        return None
    return _get_postgres_checkpointer(db_url).conn


def get_checkpointer() -> Union["PostgresSaver", MemorySaver]:
    """
    Creates the checkpointer that persists conversation state across graph invocations (ADR-007).

    Uses a pooled PostgresSaver when DATABASE_URL is set, so state survives across
    serverless instances. The saver and its pool are shared per process per URL.

    FALLBACK: returns a fresh in-memory MemorySaver when DATABASE_URL is absent or a placeholder,
    except on Vercel, where that raises CheckpointerUnavailableError. A configured but unreachable
    database also raises instead of falling back, since silently losing cross-request state is
    the failure ADR-007 prevents.
    """
    db_url = _get_database_url()
    if db_url is None:
        if settings.is_vercel():
            raise CheckpointerUnavailableError(
                f"{DATABASE_URL_ENV} is not set. In-memory checkpointing is refused on Vercel, "
                "where each request may run on a different instance."
            )
        return MemorySaver()
    return _get_postgres_checkpointer(db_url)
