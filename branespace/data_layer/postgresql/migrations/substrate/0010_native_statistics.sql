-- Optional native observations: canonical event plus a rebuildable normalized projection.
CREATE UNIQUE INDEX events_native_stat_invocation ON events
    (((payload_json::jsonb ->> 'invocation_id') COLLATE "C"))
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';
CREATE INDEX events_native_stat_created ON events (created_at, id)
    WHERE event_type = 'kernel.native_stats.recorded' AND source = 'kernel.native_stats';
CREATE INDEX events_native_stat_run_intent ON events
    (((payload_json::jsonb ->> 'job_id') COLLATE "C"),
     ((payload_json::jsonb ->> 'run_id') COLLATE "C"))
    WHERE event_type = 'kernel.agent.move.model_inference.intent_recorded'
      AND source = 'kernel.agent.runtime';
CREATE INDEX events_native_stat_model_started ON events
    (((payload_json::jsonb ->> 'invocation_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.model.invocation.started' AND source = 'kernel.model.invocation';
CREATE INDEX events_native_stat_attempt_day ON events (event_type, source, created_at);

CREATE TABLE native_stat_metrics (
    metric_id TEXT COLLATE "C" PRIMARY KEY,
    label TEXT NOT NULL,
    unit TEXT NOT NULL,
    numeric_kind TEXT NOT NULL CHECK (numeric_kind IN ('integer', 'real'))
);
INSERT INTO native_stat_metrics (metric_id, label, unit, numeric_kind) VALUES
    ('ai.tokens.input', 'Input tokens', 'tokens', 'integer'),
    ('ai.tokens.output', 'Output tokens', 'tokens', 'integer');

CREATE TABLE native_stat_observations (
    source_event_id TEXT COLLATE "C" PRIMARY KEY REFERENCES events(id),
    invocation_id TEXT COLLATE "C" NOT NULL UNIQUE
);
CREATE TABLE native_stat_values (
    source_event_id TEXT COLLATE "C" NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id TEXT COLLATE "C" NOT NULL REFERENCES native_stat_metrics(metric_id),
    value NUMERIC NOT NULL CHECK (value >= 0 AND value <= 9007199254740991),
    PRIMARY KEY (source_event_id, metric_id)
);
CREATE INDEX native_stat_values_by_metric ON native_stat_values(metric_id, source_event_id);

CREATE FUNCTION validate_native_stat_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.source_event_id
          AND e.event_type = 'kernel.native_stats.recorded' AND e.source = 'kernel.native_stats'
          AND e.payload_json::jsonb -> 'schema_version' = '1'::jsonb
          AND (e.payload_json::jsonb ->> 'invocation_id') COLLATE "C" = NEW.invocation_id
    ) THEN
        RAISE EXCEPTION 'Native statistic observation requires its source event';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER native_stat_observation_source_guard BEFORE INSERT ON native_stat_observations
    FOR EACH ROW EXECUTE FUNCTION validate_native_stat_observation();

CREATE FUNCTION validate_native_stat_value() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM events e
        JOIN native_stat_metrics d ON d.metric_id = NEW.metric_id
        WHERE e.id = NEW.source_event_id
          AND d.numeric_kind = 'integer' AND NEW.value = trunc(NEW.value)
          AND jsonb_typeof(e.payload_json::jsonb -> 'metrics' -> NEW.metric_id) = 'number'
          AND (e.payload_json::jsonb -> 'metrics' ->> NEW.metric_id) ~ '^(0|[1-9][0-9]*)$'
          AND (e.payload_json::jsonb -> 'metrics' ->> NEW.metric_id)::numeric = NEW.value
    ) THEN
        RAISE EXCEPTION 'Native statistic value must match its source event and definition';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER native_stat_value_source_guard BEFORE INSERT ON native_stat_values
    FOR EACH ROW EXECUTE FUNCTION validate_native_stat_value();

CREATE FUNCTION reject_native_stat_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Rebuild native statistic projections from their source events';
END;
$$;
CREATE TRIGGER native_stat_observation_update_guard BEFORE UPDATE ON native_stat_observations
    FOR EACH STATEMENT EXECUTE FUNCTION reject_native_stat_update();
CREATE TRIGGER native_stat_value_update_guard BEFORE UPDATE ON native_stat_values
    FOR EACH STATEMENT EXECUTE FUNCTION reject_native_stat_update();
