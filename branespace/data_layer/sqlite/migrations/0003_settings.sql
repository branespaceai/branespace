-- Scoped kernel settings registry.
CREATE TABLE settings (
    scope_type TEXT NOT NULL CHECK (length(trim(scope_type)) > 0),
    scope_id TEXT NOT NULL CHECK (length(trim(scope_id)) > 0),
    key TEXT NOT NULL CHECK (length(trim(key)) > 0),
    value_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (scope_type, scope_id, key)
);

CREATE INDEX settings_scope_idx ON settings(scope_type, scope_id);
