"""Against a real TimescaleDB. Runs when MONICOMM_TEST_DATABASE_URL is set (CI sets it); the
database is emptied first, so never point it at a database whose data you need."""

import json
import os
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from app import db
from app.core import inventory
from app.core.config import Settings
from app.db import policies
from app.history import query as hq
from app.history.ingest import Ingester

URL = os.environ.get("MONICOMM_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="MONICOMM_TEST_DATABASE_URL not set")
DAY = "2026-12-01"
PRI = {"err": 3, "notice": 5}
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _connect(tries=30):
    for _ in range(tries):  # the image may still be finishing its first start
        try:
            return psycopg.connect(URL, autocommit=True)
        except psycopg.OperationalError:
            time.sleep(2)
    return psycopg.connect(URL, autocommit=True)


@pytest.fixture(scope="module")
def pool():
    with _connect() as conn:
        for name in ("metric_1h",):
            conn.execute(f"DROP MATERIALIZED VIEW IF EXISTS {name} CASCADE")
        for table in ("metric", "event", "ingest_offset", "schema_migration"):
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    p = ConnectionPool(URL, min_size=1, max_size=2, open=True)
    yield p
    p.close()


@pytest.fixture(autouse=True)
def all_collectors(monkeypatch):
    monkeypatch.setattr(inventory, "allowed_collectors", lambda: None)


def test_migrations_run_once_and_policies_apply(pool):
    with pool.connection() as conn:
        assert db.migrate(conn) == ["001_history.sql"]
        assert db.migrate(conn) == []
        policies.apply(conn, Settings(metrics_raw_days=7))
        policies.apply(conn, Settings(metrics_raw_days=30))  # changing a policy works
        rows = conn.execute(
            "SELECT hypertable_name, config->>'drop_after' FROM timescaledb_information.jobs"
            " WHERE proc_name = 'policy_retention' ORDER BY 1"
        ).fetchall()
    got = dict(rows)
    assert (got["event"], got["metric"]) == ("30 days", "30 days")
    assert sorted(got.values()) == ["30 days", "30 days", "365 days"]  # + the roll-up


def snmp(ip, t, octets, oper=1):
    return {
        "collector_id": "c1",
        "source_ip": ip,
        "measurement": "snmp_interface",
        "polled_at": int(t.timestamp() * 1000),
        "tags": {"index": "1", "ifName": "Gi0/1"},
        "fields": {"ifOperStatus": oper, "ifHCInOctets": octets, "ifHighSpeed": 1000},
    }


def syslog(ip, t, severity):
    message = f"%LINK-{PRI[severity]}-UPDOWN: Interface Gi0/1, changed state to down"
    return {
        "kind": "syslog",
        "collector_id": "c1",
        "source_ip": ip,
        "received_at": t.isoformat(),
        "raw": f"<{184 + PRI[severity]}>Dec  1 10:00:00 r1 {message}",
        "syslog": {"severity": severity, "hostname": "r1", "message": message},
    }


def append(path, records, partial=""):
    with path.open("a", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
        f.write(partial)


def test_ingest_then_query(pool, tmp_path):
    day = tmp_path / DAY
    day.mkdir()
    append(day / "snmp_metric.jsonl", [snmp("10.0.0.1", T0, 0)])
    ing = Ingester(tmp_path, pool, backfill=False)
    ing.start()  # first start: begins at the end of the existing file
    assert ing.poll_once() == 0

    samples = [
        snmp(ip, T0 + timedelta(minutes=m), m * 7_500_000)
        for m in range(1, 6)
        for ip in ("10.0.0.1", "10.0.0.2")
    ]
    append(day / "snmp_metric.jsonl", samples, partial='{"half": ')
    append(day / "syslog.jsonl", [syslog("10.0.0.1", T0, "err"), syslog("10.0.0.2", T0, "notice")])
    (day / "trap.jsonl").write_text("not json\n[1]\n", encoding="utf-8")
    stored = ing.poll_once()
    assert stored > 0
    assert ing.poll_once() == 0  # nothing new; the partial line waits

    again = Ingester(tmp_path, pool)  # a restart resumes from the stored offsets
    again.start()
    assert again.offsets == ing.offsets

    req = hq.QueryRequest.model_validate(
        {
            "from": T0.isoformat(),
            "to": (T0 + timedelta(hours=1)).isoformat(),
            "queries": [
                {"metric": "if_in_bps", "group_by": "instance"},
                {"metric": "if_oper_up", "group_by": "device", "filters": {"instances": ["Gi0/1"]}},
                {"metric": "events", "group_by": "severity", "shape": "total"},
                {"metric": "cpu_pct"},
            ],
        }
    )
    names = {"10.0.0.1": "core-1"}
    with pool.connection() as conn:
        res = hq.run(conn, req, lambda q: hq.Scope(None, names))
    bps = {s.name: s.points for s in res[0].series}
    assert set(bps) == {"core-1 Gi0/1", "10.0.0.2 Gi0/1"}
    assert bps["core-1 Gi0/1"][-1].v == pytest.approx(1_000_000.0)  # 7.5 MB/min = 1 Mbit/s
    assert {s.group for s in res[1].series} == {"10.0.0.1", "10.0.0.2"}
    assert {t.group: t.value for t in res[2].totals} == {"err": 1.0, "notice": 1.0}
    assert res[3].series == []

    only = lambda q: hq.Scope(frozenset({"10.0.0.2"}), names)  # noqa: E731
    with pool.connection() as conn:
        res = hq.run(conn, req, only)
    assert [s.group for s in res[0].series] == ["10.0.0.2|Gi0/1"]

    long = req.model_copy(update={"end": T0 + timedelta(days=3)})
    with pool.connection() as conn:
        res = hq.run(conn, long, lambda q: hq.Scope(None, names))
    assert res[0].resolution == "hourly"
    assert res[0].series and res[0].series[0].points[0].v == pytest.approx(1_000_000.0)


def test_query_is_read_only(pool):
    with (
        pool.connection() as conn,
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
        conn.transaction(),
    ):
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("DELETE FROM metric")


def test_startup_prepares_through_the_shared_pool(pool):
    from app.history import startup

    try:
        startup.prepare(Settings(database_url=URL))  # already migrated: only the policies run
        with db.pool().connection() as conn:
            assert conn.execute("SELECT count(*) FROM schema_migration").fetchone()[0] == 1
    finally:
        db.close()
