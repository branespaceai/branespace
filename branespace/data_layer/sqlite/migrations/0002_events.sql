-- Append-only kernel event ledger.
CREATE TABLE events (
    sequence INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL CHECK (length(trim(event_type)) > 0),
    actor_id TEXT,
    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX events_event_type_idx ON events(event_type);
