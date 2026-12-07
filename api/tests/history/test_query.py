from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.history import query as hq
from app.history.catalog import METRICS

START = datetime(2026, 12, 1, tzinfo=UTC)


def request(hours=1, **query):
    return hq.QueryRequest.model_validate(
        {
            "from": START.isoformat(),
            "to": (START + timedelta(hours=hours)).isoformat(),
            "queries": [{"metric": "cpu_pct", **query}],
        }
    )


def test_catalog_is_consistent():
    for m in METRICS.values():
        assert m.default_agg in m.aggs
        assert "none" in m.group_bys


@pytest.mark.parametrize(
    "query",
    [
        {"metric": "nope"},
        {"metric": "events", "agg": "avg"},
        {"metric": "ping_rtt_ms", "group_by": "instance"},
        {"metric": "cpu_pct", "group_by": "severity"},
        {"metric": "cpu_pct", "sql": "DROP TABLE metric"},
        {"metric": "cpu_pct", "filters": {"where": "1=1"}},
    ],
)
def test_rejects_unknown_or_wrong_queries(query):
    with pytest.raises(ValidationError):
        hq.QueryRequest.model_validate(
            {"from": "2026-12-01T00:00:00Z", "to": "2026-12-01T01:00:00Z", "queries": [query]}
        )


def test_rejects_bad_ranges():
    for to in ("2026-12-01T00:00:00Z", "2028-12-01T00:00:00Z"):
        with pytest.raises(ValidationError):
            hq.QueryRequest.model_validate(
                {"from": "2026-12-01T00:00:00Z", "to": to, "queries": [{"metric": "cpu_pct"}]}
            )


def test_naive_times_are_utc():
    req = hq.QueryRequest.model_validate(
        {
            "from": "2026-12-01T00:00:00",
            "to": "2026-12-01T01:00:00",
            "queries": [{"metric": "cpu_pct"}],
        }
    )
    assert req.start.tzinfo is UTC


def test_interval_steps():
    assert hq.interval_for(timedelta(hours=1), False, None) == 60
    assert hq.interval_for(timedelta(days=1), False, None) == 300
    assert hq.interval_for(timedelta(days=30), True, None) == 7200
    assert hq.interval_for(timedelta(hours=1), True, None) == 3600
    assert hq.interval_for(timedelta(hours=1), False, 900) == 900
    assert hq.interval_for(timedelta(days=400), True, None) == 86400


def test_sql_uses_parameters_only():
    q = request(metric="if_in_bps", group_by="instance", filters={"instances": ["x'; --"]}).queries[
        0
    ]
    scope = hq.Scope(ips=frozenset({"10.0.0.1"}), names={})
    sql, params = hq.build_sql(q, START, START + timedelta(hours=1), scope, 60, False)
    assert "x'" not in sql
    assert params["instances"] == ["x'; --"]
    assert params["ips"] == ["10.0.0.1"]
    assert "FROM metric " in sql
    assert "device_ip || '|' || instance" in sql


def test_sql_hourly_and_events_and_totals():
    q = request(agg="avg").queries[0]
    sql, _ = hq.build_sql(q, START, START, hq.Scope(None, {}), 3600, True)
    assert "FROM metric_1h" in sql and "sum(sum) / nullif(sum(count), 0)" in sql
    ev = hq.Query(
        metric="events",
        group_by="severity",
        shape="total",
        filters={"severities": ["err"], "kinds": ["trap"], "event_types": ["link"]},
    )
    sql, params = hq.build_sql(ev, START, START, hq.Scope(None, {}), 60, False)
    assert "FROM event" in sql and "LIMIT %(limit)s" in sql and "metric =" not in sql
    assert (
        params["severity"] == ["err"] and params["kind"] == ["trap"] and params["type"] == ["link"]
    )


def test_labels():
    m = METRICS["if_in_bps"]
    names = {"10.0.0.1": "core-1"}
    assert hq.label("10.0.0.1|Gi0/1", "instance", m, names) == "core-1 Gi0/1"
    assert hq.label("10.0.0.1", "device", m, names) == "core-1"
    assert hq.label("", "none", m, names) == "Traffic in"
    assert hq.label(hq.OTHER, "device", m, names) == "Other"
    assert hq.label("err", "severity", m, names) == "err"


def test_fold_keeps_the_biggest_and_merges_the_rest():
    t1, t2 = START, START + timedelta(minutes=1)
    rows = [(t, f"d{i}", float(i)) for i in range(12) for t in (t1, t2)]
    rows.append((t2, "d0", None))
    out = hq.fold(rows, "sum")
    assert len(out) == hq.MAX_SERIES
    assert "d11" in out and "d0" not in out
    assert [p.v for p in out[hq.OTHER]] == [10.0, 10.0]  # d0..d4: 0+1+2+3+4
    assert hq.fold(rows, "max")[hq.OTHER][0].v == 4.0
    assert hq.fold(rows, "min")[hq.OTHER][0].v == 0.0
    assert hq.fold(rows, "avg")[hq.OTHER][0].v == 2.0
    assert hq._combine("avg", []) is None


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.sql = []

    @contextmanager
    def transaction(self):
        yield

    def execute(self, sql, params=None):
        self.sql.append(sql)
        rows = self.rows

        class Cur:
            def fetchall(self):
                return rows

        return Cur()


def test_run_series_and_totals():
    conn = FakeConn([(START, "10.0.0.1", 5.0), (START, "10.0.0.2", float("nan"))])
    req = request()
    res = hq.run(conn, req, lambda q: hq.Scope(None, {"10.0.0.1": "core-1"}))
    assert conn.sql[0] == "SET TRANSACTION READ ONLY"
    assert "statement_timeout" in conn.sql[1]
    names = {s.name: s.points[0].v for s in res[0].series}
    assert names == {"core-1": 5.0, "10.0.0.2": None}
    conn = FakeConn([("10.0.0.1", 7)])
    res = hq.run(conn, request(hours=72, shape="total"), lambda q: hq.Scope(None, {}))
    assert res[0].resolution == "hourly" and res[0].totals[0].value == 7.0


def test_run_skips_queries_that_match_no_device():
    conn = FakeConn([])
    res = hq.run(conn, request(), lambda q: hq.Scope(frozenset(), {}))
    assert res[0].series == [] and len(conn.sql) == 2
