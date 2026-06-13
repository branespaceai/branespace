CREATE TABLE plugin_lifecycle (
    plugin_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(trim(plugin_id)) > 0
        AND plugin_id = trim(plugin_id)
    ),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0 AND name = trim(name)),
    version TEXT NOT NULL CHECK (length(trim(version)) > 0 AND version = trim(version)),
    state TEXT NOT NULL CHECK (state IN ('installed', 'enabled', 'disabled')),
    source_root TEXT NOT NULL CHECK (
        length(trim(source_root)) > 0
        AND source_root = trim(source_root)
    ),
    manifest_path TEXT NOT NULL CHECK (
        length(trim(manifest_path)) > 0
        AND manifest_path = trim(manifest_path)
    ),
    installed_at TEXT NOT NULL CHECK (
        length(trim(installed_at)) > 0
        AND installed_at = trim(installed_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (
        length(trim(updated_at)) > 0
        AND updated_at = trim(updated_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX plugin_lifecycle_state_idx
ON plugin_lifecycle (state, plugin_id);
