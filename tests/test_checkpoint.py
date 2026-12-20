"""Checkpointer selection tests (ADR-007)."""
import pytest
# Load the real Postgres saver before any test patches psycopg_pool.ConnectionPool:
# its module subscripts ConnectionPool[...] at import time.
import langgraph.checkpoint.postgres  # noqa: F401
from langgraph.checkpoint.memory import MemorySaver
from psycopg_pool import ConnectionPool

from app.memory import checkpoint


@pytest.fixture(autouse=True)
def _fresh_checkpointer_cache(monkeypatch):
    """Each test sees an empty per-process Postgres saver cache."""
    monkeypatch.setattr(checkpoint, "_postgres_checkpointers", {})


@pytest.mark.parametrize("db_url", [None, "", "   ", "placeholder", "postgresql://your_user:your_password@host/db"])
def test_get_checkpointer_falls_back_to_memory_saver_without_real_database_url(monkeypatch, db_url):
    if db_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", db_url)

    saver = checkpoint.get_checkpointer()

    assert isinstance(saver, MemorySaver)
    assert saver is not checkpoint.get_checkpointer(), "each call must return an isolated MemorySaver"


class _FakePool:
    check_connection = ConnectionPool.check_connection

    def __init__(self, conninfo, **options):
        self.conninfo = conninfo
        self.options = options
        self.waited_with = None
        self.closed = False

    def wait(self, timeout):
        self.waited_with = timeout

    def close(self):
        self.closed = True


class _FakePostgresSaver:
    def __init__(self, conn):
        self.conn = conn
        self.setup_called = False

    def setup(self):
        self.setup_called = True


def _use_fake_postgres(monkeypatch, pool_cls, saver_cls):
    """Patch the library classes that get_checkpointer imports lazily."""
    monkeypatch.setattr("psycopg_pool.ConnectionPool", pool_cls)
    monkeypatch.setattr("langgraph.checkpoint.postgres.PostgresSaver", saver_cls)


def test_get_checkpointer_uses_pooled_postgres_saver_when_database_url_set(monkeypatch):
    from psycopg.rows import dict_row

    db_url = "postgresql://user:secret@db.example.com/research"
    monkeypatch.setenv("DATABASE_URL", db_url)
    _use_fake_postgres(monkeypatch, _FakePool, _FakePostgresSaver)

    saver = checkpoint.get_checkpointer()

    assert isinstance(saver, _FakePostgresSaver)
    assert saver.setup_called, "PostgresSaver.setup() must create the checkpoint tables"
    pool = saver.conn
    assert pool.conninfo == db_url
    assert pool.options["kwargs"] == {
        "autocommit": True,
        "prepare_threshold": None,
        "row_factory": dict_row,
        # Fail fast instead of hanging on connections that died while the instance was frozen.
        "connect_timeout": 5,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    }
    assert (pool.options["min_size"], pool.options["max_size"]) == (1, 2), "serverless instances must hold few connections"
    assert pool.options["timeout"] == 8.0, "waiting for a pooled connection must fit a function's time budget"
    assert pool.options["max_idle"] < 300, "idle connections must be retired before Neon's ~5 min suspend"
    assert pool.options["check"] == ConnectionPool.check_connection, "stale connections from frozen instances must be replaced"
    assert pool.waited_with is not None, "pool must verify connectivity before the graph runs"


class _UnreachablePool(_FakePool):
    instances = []

    def __init__(self, conninfo, **options):
        super().__init__(conninfo, **options)
        _UnreachablePool.instances.append(self)

    def wait(self, timeout):
        from psycopg_pool import PoolTimeout
        raise PoolTimeout(f"couldn't get a connection to {self.conninfo}")


def test_get_checkpointer_raises_without_leaking_credentials_when_database_unreachable(monkeypatch):
    """Must fail loudly, never fall back to MemorySaver (ADR-007), and release the pool."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:s3cr3t-pw@db.example.com/research")
    monkeypatch.setattr(_UnreachablePool, "instances", [])
    _use_fake_postgres(monkeypatch, _UnreachablePool, _FakePostgresSaver)

    with pytest.raises(checkpoint.CheckpointerUnavailableError) as exc_info:
        checkpoint.get_checkpointer()

    assert "s3cr3t-pw" not in str(exc_info.value)
    assert "db.example.com" not in str(exc_info.value)
    assert _UnreachablePool.instances[0].closed, "pool must be closed so its background workers stop retrying"


def test_get_checkpointer_refuses_memory_saver_on_vercel_without_database_url(monkeypatch):
    """On Vercel a missing DATABASE_URL must fail loudly: MemorySaver loses state across instances."""
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", "placeholder")

    with pytest.raises(checkpoint.CheckpointerUnavailableError, match="DATABASE_URL"):
        checkpoint.get_checkpointer()


def test_real_pool_unreachable_database_exposes_no_credentials(monkeypatch, caplog):
    """Uses a real ConnectionPool: the error, its chain and the logs must not carry DSN details."""
    monkeypatch.setattr(checkpoint, "POOL_CONNECT_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setenv("DATABASE_URL", "postgresql://leakuser:s3cr3t-pw@127.0.0.1:1/research?connect_timeout=1")

    with pytest.raises(checkpoint.CheckpointerUnavailableError) as exc_info:
        checkpoint.get_checkpointer()

    exc = exc_info.value
    assert exc.__cause__ is None and exc.__suppress_context__, "driver errors can echo host/user; do not chain them"
    for text in (str(exc), repr(exc), caplog.text):
        assert "s3cr3t-pw" not in text
        assert "leakuser" not in text


class _ClosablePool(_FakePool):
    instances = []

    def __init__(self, conninfo, **options):
        super().__init__(conninfo, **options)
        _ClosablePool.instances.append(self)


@pytest.mark.parametrize(
    "setup_error, expected",
    [
        (lambda: __import__("psycopg").errors.InsufficientPrivilege("permission denied for schema public"),
         "CheckpointerUnavailableError"),
        (lambda: ValueError("unexpected bug in setup"), "ValueError"),
    ],
    ids=["database-error-is-wrapped", "programming-error-propagates"],
)
def test_pool_is_closed_when_checkpointer_setup_fails(monkeypatch, setup_error, expected):
    class _FailingSaver(_FakePostgresSaver):
        def setup(self):
            raise setup_error()

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db.example.com/research")
    monkeypatch.setattr(_ClosablePool, "instances", [])
    _use_fake_postgres(monkeypatch, _ClosablePool, _FailingSaver)

    with pytest.raises(Exception) as exc_info:
        checkpoint.get_checkpointer()

    assert type(exc_info.value).__name__ == expected
    assert _ClosablePool.instances[0].closed, "pool workers must stop on any creation failure"


class _CountingPool(_FakePool):
    created = 0

    def __init__(self, conninfo, **options):
        super().__init__(conninfo, **options)
        _CountingPool.created += 1


def test_postgres_checkpointer_is_reused_per_database_url(monkeypatch):
    """Repeated graph builds (one per Streamlit session, or per request) must not leak pools."""
    monkeypatch.setattr(_CountingPool, "created", 0)
    _use_fake_postgres(monkeypatch, _CountingPool, _FakePostgresSaver)

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db.example.com/research")
    first = checkpoint.get_checkpointer()
    second = checkpoint.get_checkpointer()
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@other.example.com/research")
    third = checkpoint.get_checkpointer()

    assert first is second
    assert third is not first
    assert _CountingPool.created == 2


def test_get_postgres_pool_is_none_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert checkpoint.get_postgres_pool() is None


def test_get_postgres_pool_shares_the_checkpointer_pool(monkeypatch):
    """The rate limiter uses the same small pool, so it adds no connections per instance."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@db.example.com/research")
    _use_fake_postgres(monkeypatch, _FakePool, _FakePostgresSaver)

    pool = checkpoint.get_postgres_pool()

    assert isinstance(pool, _FakePool)
    assert pool is checkpoint.get_checkpointer().conn
