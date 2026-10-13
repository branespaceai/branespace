-- Existing runtime projections for the blank-namespace R&D proof.
-- RuntimeService owns their canonical events and state transitions.
CREATE TABLE jobs (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    job_type TEXT NOT NULL CHECK (length(btrim(job_type)) > 0 AND job_type = btrim(job_type)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);
CREATE INDEX jobs_state_idx ON jobs(state);

CREATE TABLE runs (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    job_id TEXT COLLATE "C" NOT NULL REFERENCES jobs(id)
        CHECK (length(btrim(job_id)) > 0 AND job_id = btrim(job_id)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);
CREATE INDEX runs_job_id_idx ON runs(job_id);
CREATE INDEX runs_state_idx ON runs(state);

CREATE TABLE moves (
    id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(id)) > 0 AND id = btrim(id)),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id)
        CHECK (length(btrim(run_id)) > 0 AND run_id = btrim(run_id)),
    sequence BIGINT NOT NULL CHECK (sequence > 0),
    move_type TEXT NOT NULL CHECK (length(btrim(move_type)) > 0 AND move_type = btrim(move_type)),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    payload_json TEXT NOT NULL CHECK (jsonb_typeof(payload_json::jsonb) = 'object'),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    UNIQUE (run_id, sequence)
);
CREATE INDEX moves_state_idx ON moves(state);
