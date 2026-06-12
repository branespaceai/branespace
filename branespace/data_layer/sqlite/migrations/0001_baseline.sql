-- Squashed Milestone 0 baseline schema for the blank kernel.

CREATE TABLE events (
    sequence INTEGER PRIMARY KEY CHECK (sequence > 0),
    id TEXT NOT NULL UNIQUE CHECK (length(trim(id)) > 0 AND id = trim(id)),
    event_type TEXT NOT NULL CHECK (
        length(trim(event_type)) > 0
        AND event_type = trim(event_type)
    ),
    actor_id TEXT CHECK (
        actor_id IS NULL
        OR (
            typeof(actor_id) = 'text'
            AND length(actor_id) > 0
            AND actor_id = trim(actor_id)
        )
    ),
    source TEXT NOT NULL CHECK (length(trim(source)) > 0 AND source = trim(source)),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX events_event_type_idx ON events(event_type);

CREATE TRIGGER events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TABLE settings (
    scope_type TEXT NOT NULL CHECK (
        length(trim(scope_type)) > 0
        AND scope_type = trim(scope_type)
    ),
    scope_id TEXT NOT NULL CHECK (length(trim(scope_id)) > 0 AND scope_id = trim(scope_id)),
    key TEXT NOT NULL CHECK (length(trim(key)) > 0 AND key = trim(key)),
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (scope_type, scope_id, key)
);

CREATE INDEX settings_scope_idx ON settings(scope_type, scope_id);

CREATE TABLE jobs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    job_type TEXT NOT NULL CHECK (length(trim(job_type)) > 0 AND job_type = trim(job_type)),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX jobs_state_idx ON jobs(state);

CREATE TABLE runs (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    job_id TEXT NOT NULL CHECK (length(trim(job_id)) > 0 AND job_id = trim(job_id))
        REFERENCES jobs(id),
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX runs_job_id_idx ON runs(job_id);
CREATE INDEX runs_state_idx ON runs(state);

CREATE TABLE moves (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0 AND run_id = trim(run_id))
        REFERENCES runs(id),
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    move_type TEXT NOT NULL CHECK (
        length(trim(move_type)) > 0
        AND move_type = trim(move_type)
    ),
    state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    payload_json TEXT NOT NULL CHECK (
        json_valid(payload_json)
        AND json_type(payload_json) = 'object'
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (run_id, sequence)
);

CREATE INDEX moves_run_id_sequence_idx ON moves(run_id, sequence);
CREATE INDEX moves_state_idx ON moves(state);

CREATE TABLE branes (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    brane_type TEXT NOT NULL CHECK (
        length(trim(brane_type)) > 0
        AND brane_type = trim(brane_type)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX branes_type_created_idx
ON branes (brane_type, created_at);

CREATE TABLE relations (
    id TEXT NOT NULL PRIMARY KEY CHECK (length(trim(id)) > 0 AND id = trim(id)),
    relation_type TEXT NOT NULL CHECK (
        length(trim(relation_type)) > 0
        AND relation_type = trim(relation_type)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    weight REAL NOT NULL DEFAULT 1.0 CHECK (weight >= 0.0),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relations_type_created_idx
ON relations (relation_type, created_at);

CREATE TABLE relation_participants (
    relation_id TEXT NOT NULL CHECK (
        length(trim(relation_id)) > 0
        AND relation_id = trim(relation_id)
    ),
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL CHECK (length(trim(role)) > 0 AND role = trim(role)),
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
    target_id TEXT NOT NULL CHECK (length(trim(target_id)) > 0 AND target_id = trim(target_id)),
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

CREATE TRIGGER branes_relation_participants_update_guard
BEFORE UPDATE OF id ON branes
WHEN EXISTS (
    SELECT 1
    FROM relation_participants
    WHERE target_type = 'brane'
        AND target_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'brane is referenced by relation participant');
END;
