"""A real TimescaleDB for tests: MONICOMM_TEST_DATABASE_URL (CI sets it). `reset()` drops every
Monicomm table first, so never point it at a database whose data you need."""

import os
import time

import psycopg
import pytest

URL = os.environ.get("MONICOMM_TEST_DATABASE_URL", "")
needs_db = pytest.mark.skipif(not URL, reason="MONICOMM_TEST_DATABASE_URL not set")
TABLES = (
    "dashboard_share",
    "team_member",
    "team",
    "dashboard_star",
    "dashboard_archive",
    "dashboard",
    "metric",
    "event",
    "ingest_offset",
    "schema_migration",
)


def connect(tries: int = 30) -> psycopg.Connection:
    for _ in range(tries):  # the image may still be finishing its first start
        try:
            return psycopg.connect(URL, autocommit=True)
        except psycopg.OperationalError:
            time.sleep(2)
    return psycopg.connect(URL, autocommit=True)


def reset() -> None:
    with connect() as conn:
        conn.execute("DROP MATERIALIZED VIEW IF EXISTS metric_1h CASCADE")
        for table in TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
