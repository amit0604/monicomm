from app.history.rows import Rates, event_row, metric_rows

T0 = 1_764_064_800_000  # 2025-11-25T10:00:00Z in ms


def rec(measurement, fields, tags=None, t=T0, ip="10.0.0.1"):
    return {
        "schema": "monicomm.snmp_metric.v1",
        "collector_id": "c1",
        "source_ip": ip,
        "measurement": measurement,
        "polled_at": t,
        "tags": tags or {},
        "fields": fields,
    }


def by_metric(rows):
    return {(r.metric, r.instance): r.value for r in rows}


def test_ping_reachable_and_rtt():
    rows = metric_rows(
        rec("ping", {"result_code": 0, "percent_packet_loss": 0, "average_response_ms": 3.2}),
        Rates(),
    )
    assert by_metric(rows) == {
        ("reachable", ""): 1.0,
        ("ping_loss_pct", ""): 0.0,
        ("ping_rtt_ms", ""): 3.2,
    }


def test_ping_down_has_no_rtt():
    rows = metric_rows(rec("ping", {"result_code": 1, "percent_packet_loss": 100}), Rates())
    assert by_metric(rows) == {("reachable", ""): 0.0, ("ping_loss_pct", ""): 100.0}


def test_uptime_ticks_become_seconds():
    rows = metric_rows(rec("snmp_system", {"sysUpTime": 12345600}), Rates())
    assert by_metric(rows) == {("uptime_s", ""): 123456.0}


def test_cisco_cpu_and_memory():
    rows = metric_rows(
        rec(
            "snmp_cisco_cpu",
            {"cpmCPUTotal5minRev": 12, "cpmCPUMemoryUsed": 300, "cpmCPUMemoryFree": 700},
            {"index": "1"},
        ),
        Rates(),
    )
    assert by_metric(rows) == {("cpu_pct", "1"): 12.0, ("memory_pct", "1"): 30.0}


def test_juniper_zero_temperature_is_no_sensor():
    fields = {"jnxOperatingCPU": 5, "jnxOperatingBuffer": 40, "jnxOperatingTemp": 0}
    rows = metric_rows(rec("snmp_juniper_operating", fields, {"index": "9.1"}), Rates())
    assert ("temperature_c", "9.1") not in by_metric(rows)
    assert by_metric(rows)[("cpu_pct", "9.1")] == 5.0


def test_interface_rates_need_two_samples():
    rates = Rates()
    tags = {"index": "3", "ifName": "Gi0/1"}
    first = {
        "ifOperStatus": 1,
        "ifHCInOctets": 0,
        "ifHCOutOctets": 0,
        "ifInErrors": 0,
        "ifHighSpeed": 1000,
    }
    assert by_metric(metric_rows(rec("snmp_interface", first, tags), rates)) == {
        ("if_oper_up", "Gi0/1"): 1.0
    }
    second = {
        "ifOperStatus": 2,
        "ifHCInOctets": 1_250_000_000,
        "ifHCOutOctets": 125_000_000,
        "ifInErrors": 60,
        "ifHighSpeed": 1000,
    }
    got = by_metric(metric_rows(rec("snmp_interface", second, tags, T0 + 60_000), rates))
    assert got[("if_oper_up", "Gi0/1")] == 0.0
    assert got[("if_in_bps", "Gi0/1")] == round(1e10 / 60, 1)
    assert got[("if_in_util_pct", "Gi0/1")] == 16.67
    assert got[("if_out_util_pct", "Gi0/1")] == 1.67
    assert got[("if_in_errors_ps", "Gi0/1")] == 1.0


def test_counter_reset_gives_no_rate():
    rates = Rates()
    metric_rows(rec("snmp_interface", {"ifHCInOctets": 500}, {"index": "1"}), rates)
    rows = metric_rows(
        rec("snmp_interface", {"ifHCInOctets": 10}, {"index": "1"}, T0 + 60_000), rates
    )
    assert rows == []


def test_bad_records_give_nothing():
    assert metric_rows({"fields": "x"}, Rates()) == []
    assert metric_rows(rec("ping", {"result_code": 0}, ip=""), Rates()) == []
    assert metric_rows(rec("snmp_system", {"sysUpTime": True}), Rates()) == []
    assert metric_rows(rec("unknown", {"a": 1}), Rates()) == []


def test_event_row_from_syslog():
    row = event_row(
        {
            "kind": "syslog",
            "source_ip": "10.0.0.2",
            "received_at": "2026-11-25T10:00:00Z",
            "raw": "<187>Nov 25 10:00:00 r1 " + "x" * 2000,
            "syslog": {"severity": "err", "hostname": "r1", "message": "x" * 2000},
        }
    )
    assert row is not None
    assert (row.device_ip, row.kind, row.severity) == ("10.0.0.2", "syslog", "err")
    assert len(row.message) == 1000
    assert event_row({"kind": "other"}) is None
