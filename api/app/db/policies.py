"""Retention and compression policies, from the settings. Run at start-up after the migrations, so a
changed MONICOMM_METRICS_*_DAYS / MONICOMM_EVENTS_DAYS takes effect on the next restart."""

from app.core.config import Settings

COMPRESS_AFTER = "1 day"


def apply(conn, settings: Settings) -> None:
    keep = {
        "metric": settings.metrics_raw_days,
        "metric_1h": settings.metrics_hourly_days,
        "event": settings.events_days,
    }
    with conn.transaction():
        for table, days in keep.items():
            # remove + add: the only way to change a policy's interval
            conn.execute("SELECT remove_retention_policy(%s, if_exists => true)", (table,))
            conn.execute(
                "SELECT add_retention_policy(%s, drop_after => make_interval(days => %s))",
                (table, int(days)),
            )
        conn.execute(
            "SELECT add_compression_policy('metric', compress_after => %s::interval,"
            " if_not_exists => true)",
            (COMPRESS_AFTER,),
        )
