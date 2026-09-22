-- Generic Core-native metric definitions and rebuildable observation projection.
CREATE UNIQUE INDEX events_native_stat_invocation
    ON events(json_extract(payload_json, '$.invocation_id'))
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';

CREATE TABLE native_stat_metrics (
    metric_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    unit TEXT NOT NULL,
    numeric_kind TEXT NOT NULL CHECK (numeric_kind IN ('integer', 'real'))
) STRICT;

INSERT INTO native_stat_metrics (metric_id, label, unit, numeric_kind) VALUES
    ('ai.tokens.input', 'Input tokens', 'tokens', 'integer'),
    ('ai.tokens.output', 'Output tokens', 'tokens', 'integer');

CREATE TABLE native_stat_observations (
    source_event_id TEXT PRIMARY KEY REFERENCES events(id),
    invocation_id TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE native_stat_values (
    source_event_id TEXT NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id TEXT NOT NULL REFERENCES native_stat_metrics(metric_id),
    value ANY NOT NULL CHECK (typeof(value) IN ('integer', 'real')),
    PRIMARY KEY (source_event_id, metric_id)
) STRICT;

CREATE INDEX native_stat_values_by_metric ON native_stat_values(metric_id, source_event_id);

CREATE TRIGGER native_stat_observation_source_guard
BEFORE INSERT ON native_stat_observations
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.source_event_id
        AND e.event_type = 'kernel.native_stats.recorded'
        AND e.source = 'kernel.native_stats'
        AND json_extract(e.payload_json, '$.schema_version') = 1
        AND json_extract(e.payload_json, '$.invocation_id') = NEW.invocation_id
    ) THEN RAISE(ABORT, 'Native statistic observation requires its source event') END;
END;

CREATE TRIGGER native_stat_value_source_guard
BEFORE INSERT ON native_stat_values
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM events e, json_each(e.payload_json, '$.metrics') m
        JOIN native_stat_metrics d ON d.metric_id = m.key
        WHERE e.id = NEW.source_event_id AND m.key = NEW.metric_id
        AND m.value = NEW.value AND typeof(NEW.value) = d.numeric_kind
        AND NEW.value >= 0 AND NEW.value <= 9007199254740991
    ) THEN RAISE(ABORT, 'Native statistic value must match its source event and definition') END;
END;

-- Projection repairs replay the immutable source events instead of rewriting facts.
CREATE TRIGGER native_stat_observation_update_guard
BEFORE UPDATE ON native_stat_observations
BEGIN
    SELECT RAISE(ABORT, 'Rebuild native statistic observations from their source events');
END;

CREATE TRIGGER native_stat_value_update_guard
BEFORE UPDATE ON native_stat_values
BEGIN
    SELECT RAISE(ABORT, 'Rebuild native statistic values from their source events');
END;
