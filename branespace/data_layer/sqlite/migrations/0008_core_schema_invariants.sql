-- Enforce core domain invariants at the SQLite boundary.
CREATE TABLE branes_0008_copy AS
SELECT id, brane_type, source_event_id, created_at
FROM branes;

CREATE TABLE relations_0008_copy AS
SELECT id, relation_type, source_event_id, created_at, weight, schema_version
FROM relations;

CREATE TABLE relation_participants_0008_copy AS
SELECT relation_id, position, role, target_type, target_id
FROM relation_participants;

CREATE TABLE jobs_0008_copy AS
SELECT id, job_type, state, payload_json, created_at, updated_at
FROM jobs;

CREATE TABLE runs_0008_copy AS
SELECT id, job_id, state, created_at, updated_at
FROM runs;

CREATE TABLE moves_0008_copy AS
SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
FROM moves;

DROP TABLE relation_participants;
DROP TABLE relations;
DROP TABLE branes;
DROP TABLE moves;
DROP TABLE runs;
DROP TABLE jobs;

CREATE TABLE jobs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0),
    job_type TEXT NOT NULL CHECK (length(trim(job_type)) > 0),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX jobs_state_idx ON jobs(state);

CREATE TABLE runs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0),
    job_id TEXT NOT NULL CHECK (length(trim(job_id)) > 0) REFERENCES jobs(id),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX runs_job_id_idx ON runs(job_id);
CREATE INDEX runs_state_idx ON runs(state);

CREATE TABLE moves (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0),
    run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0) REFERENCES runs(id),
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    move_type TEXT NOT NULL CHECK (length(trim(move_type)) > 0),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (run_id, sequence)
);

CREATE INDEX moves_run_id_sequence_idx ON moves(run_id, sequence);
CREATE INDEX moves_state_idx ON moves(state);

CREATE TABLE branes (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0),
    brane_type TEXT NOT NULL CHECK (length(trim(brane_type)) > 0),
    source_event_id TEXT NOT NULL CHECK (length(trim(source_event_id)) > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX branes_type_created_idx
ON branes (brane_type, created_at);

CREATE TABLE relations (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0),
    relation_type TEXT NOT NULL CHECK (length(trim(relation_type)) > 0),
    source_event_id TEXT NOT NULL CHECK (length(trim(source_event_id)) > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    weight REAL NOT NULL DEFAULT 1.0 CHECK (weight >= 0.0),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relations_type_created_idx
ON relations (relation_type, created_at);

CREATE TABLE relation_participants (
    relation_id TEXT NOT NULL CHECK (length(trim(relation_id)) > 0),
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL CHECK (length(trim(role)) > 0),
    target_type TEXT NOT NULL CHECK (
        target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    target_id TEXT NOT NULL CHECK (length(trim(target_id)) > 0),
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
);

CREATE INDEX relation_participants_target_idx
ON relation_participants (target_type, target_id, relation_id);

CREATE TRIGGER relation_participants_brane_insert_guard
BEFORE INSERT ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TRIGGER relation_participants_brane_update_guard
BEFORE UPDATE OF target_type, target_id ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TRIGGER branes_relation_participants_delete_guard
BEFORE DELETE ON branes
WHEN EXISTS (
    SELECT 1
    FROM relation_participants
    WHERE target_type = 'brane'
        AND target_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'brane is referenced by relation participant');
END;

INSERT INTO jobs (id, job_type, state, payload_json, created_at, updated_at)
SELECT id, job_type, state, payload_json, created_at, updated_at
FROM jobs_0008_copy;

INSERT INTO runs (id, job_id, state, created_at, updated_at)
SELECT id, job_id, state, created_at, updated_at
FROM runs_0008_copy;

INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json, created_at, updated_at)
SELECT id, run_id, sequence, move_type, state, payload_json, created_at, updated_at
FROM moves_0008_copy;

INSERT INTO branes (id, brane_type, source_event_id, created_at)
SELECT id, brane_type, source_event_id, created_at
FROM branes_0008_copy;

INSERT INTO relations (id, relation_type, source_event_id, created_at, weight, schema_version)
SELECT id, relation_type, source_event_id, created_at, weight, schema_version
FROM relations_0008_copy;

INSERT INTO relation_participants (relation_id, position, role, target_type, target_id)
SELECT relation_id, position, role, target_type, target_id
FROM relation_participants_0008_copy;

DROP TABLE branes_0008_copy;
DROP TABLE relations_0008_copy;
DROP TABLE relation_participants_0008_copy;
DROP TABLE jobs_0008_copy;
DROP TABLE runs_0008_copy;
DROP TABLE moves_0008_copy;
