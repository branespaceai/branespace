CREATE TABLE branes (
    id TEXT PRIMARY KEY,
    brane_type TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX branes_type_created_idx
ON branes (brane_type, created_at);

CREATE TABLE relations (
    id TEXT PRIMARY KEY,
    relation_type TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relations_type_created_idx
ON relations (relation_type, created_at);

CREATE TABLE relation_participants (
    relation_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL,
    brane_id TEXT NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, brane_id),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE,
    FOREIGN KEY (brane_id) REFERENCES branes(id)
);

CREATE INDEX relation_participants_brane_idx
ON relation_participants (brane_id, relation_id);
