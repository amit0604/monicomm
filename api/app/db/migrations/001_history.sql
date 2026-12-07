-- Metric and event history for team dashboards (plans/team-dashboards/plan.md, phase 1).
-- Retention and compression policies are set from the settings by app/db/policies.py, not here.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- One row per value: device, metric, instance (interface or sensor; '' for the whole device).
CREATE TABLE metric (
    time      timestamptz      NOT NULL,
    device_ip text             NOT NULL,
    metric    text             NOT NULL,
    instance  text             NOT NULL DEFAULT '',
    value     double precision NOT NULL
);
SELECT create_hypertable('metric', 'time', chunk_time_interval => interval '1 day');
CREATE INDEX metric_lookup ON metric (metric, device_ip, time DESC);
ALTER TABLE metric SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'metric, device_ip, instance',
    timescaledb.compress_orderby = 'time DESC'
);

-- Hourly roll-up, kept much longer than the raw rows.
CREATE MATERIALIZED VIEW metric_1h
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(interval '1 hour', time) AS time,
       device_ip,
       metric,
       instance,
       avg(value)         AS avg,
       min(value)         AS min,
       max(value)         AS max,
       sum(value)         AS sum,
       count(*)           AS count,
       last(value, time)  AS last
FROM metric
GROUP BY 1, 2, 3, 4
WITH NO DATA;
SELECT add_continuous_aggregate_policy('metric_1h',
    start_offset => interval '3 days',
    end_offset => interval '1 hour',
    schedule_interval => interval '30 minutes');

-- Syslog and traps, as parsed by the Investigator's event parser.
CREATE TABLE event (
    time      timestamptz NOT NULL,
    device_ip text        NOT NULL,
    kind      text        NOT NULL,  -- syslog | trap
    type      text        NOT NULL,  -- link, config_change, bgp, ... (investigator/events.py)
    severity  text        NOT NULL,  -- emerg .. debug
    message   text        NOT NULL
);
SELECT create_hypertable('event', 'time', chunk_time_interval => interval '1 day');
CREATE INDEX event_lookup ON event (device_ip, time DESC);

-- How far each collector file has been read (path relative to the ingest dir).
CREATE TABLE ingest_offset (
    file     text   PRIMARY KEY,
    position bigint NOT NULL  -- bytes read
);
