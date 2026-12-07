"""Start-up of the database: migrations, retention policies, then the history ingester.

Runs in the background so the api answers at once even while the database is still starting.
"""

import asyncio
import logging

from app import db
from app.core.config import Settings

from . import ingest

log = logging.getLogger(__name__)
RETRY_S = 10.0


def prepare(settings: Settings) -> None:
    with db.pool(settings).connection() as conn:
        applied = db.migrate(conn)
        if applied:
            log.info("history migrations applied: %s", ", ".join(applied))
        from app.db import policies

        policies.apply(conn, settings)


async def run(settings: Settings) -> None:
    """Prepare the database (retrying until it answers), then tail the collector files."""
    while True:
        try:
            await asyncio.to_thread(prepare, settings)
            break
        except Exception as exc:  # the db may still be starting
            log.warning("history store not ready: %s", type(exc).__name__)
            await asyncio.sleep(RETRY_S)
    if settings.ingest_enabled and settings.investigator_ingest_dir:
        ingester = ingest.Ingester(
            settings.investigator_ingest_dir,
            db.pool(settings),
            settings.ingest_poll_s,
            settings.ingest_backfill,
        )
        await ingester.run()


def enabled(settings: Settings) -> bool:
    """The database holds the saved dashboards too, so it is prepared whenever one is configured
    (also in demo mode); only the ingester needs collector files."""
    return bool(settings.database_url)
