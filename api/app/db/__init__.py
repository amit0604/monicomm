"""PostgreSQL / TimescaleDB access: a connection pool, versioned SQL migrations, retention policies.

The database holds metric and event history (plans/team-dashboards/plan.md). Everything else still
lives in JSON files. Opened lazily, so the api starts (and the tests run) without a database.
"""

import logging
import threading
from pathlib import Path

from psycopg_pool import ConnectionPool

from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).parent / "migrations"
MIGRATION_LOCK = 724_201  # pg_advisory_lock key: one api at a time runs migrations

_pool: ConnectionPool | None = None
_lock = threading.Lock()


class Unavailable(RuntimeError):
    """The database isn't configured or can't be reached."""


def pool(settings: Settings | None = None) -> ConnectionPool:
    global _pool
    settings = settings or get_settings()
    if not settings.database_url:
        raise Unavailable("no database")
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(
                settings.database_url,
                min_size=1,
                max_size=settings.db_pool_size,
                timeout=10,
                open=True,
                name="monicomm",
            )
        return _pool


def close() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def migrate(conn) -> list[str]:
    """Apply the SQL files in migrations/ not run yet, in name order. Returns their names."""
    applied: list[str] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration ("
            " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migration").fetchall()}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name in done:
                continue
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migration (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied
