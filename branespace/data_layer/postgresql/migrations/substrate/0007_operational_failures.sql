-- Rebuildable ADR-167 projections; events and typed brane relations remain truth.
CREATE TABLE operational_failures (
    failure_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    problem_key TEXT COLLATE "C" NOT NULL,
    active SMALLINT NOT NULL CHECK (active IN (0, 1)),
    revision BIGINT NOT NULL CHECK (revision > 0),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);
CREATE UNIQUE INDEX operational_failures_active_key ON operational_failures(problem_key) WHERE active = 1;
CREATE INDEX operational_failures_active_page ON operational_failures(active, failure_id);
CREATE INDEX operational_failures_problem_history ON operational_failures(problem_key, event_sequence DESC);
CREATE INDEX operational_failures_latest_event ON operational_failures(event_sequence);
CREATE TABLE operational_failure_observations (
    receipt_id TEXT COLLATE "C" PRIMARY KEY,
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);
CREATE TABLE operational_failure_requests (
    request_id TEXT COLLATE "C" PRIMARY KEY,
    failure_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object')
);
CREATE TABLE operational_failure_projection (
    singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
    event_sequence BIGINT NOT NULL DEFAULT 0 CHECK (event_sequence >= 0),
    episode_count BIGINT NOT NULL DEFAULT 0 CHECK (episode_count >= 0),
    active_count BIGINT NOT NULL DEFAULT 0 CHECK (active_count >= 0),
    observation_count BIGINT NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
    request_count BIGINT NOT NULL DEFAULT 0 CHECK (request_count >= 0)
);
INSERT INTO operational_failure_projection(singleton) VALUES (1);
CREATE INDEX operational_failure_event_watermark ON events(sequence)
    WHERE source = 'kernel.operational_failures';
CREATE INDEX operational_failure_event_history
    ON events(((payload_json::jsonb->>'failure_id') COLLATE "C"), sequence)
    WHERE source = 'kernel.operational_failures';
