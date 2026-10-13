-- Additional blank-namespace R&D proof; not an upgrade or a full Core schema.
CREATE TABLE plugin_lifecycle (
    plugin_id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(plugin_id)) > 0 AND plugin_id = btrim(plugin_id)),
    name TEXT NOT NULL CHECK (length(btrim(name)) > 0 AND name = btrim(name)),
    version TEXT NOT NULL CHECK (length(btrim(version)) > 0 AND version = btrim(version)),
    state TEXT NOT NULL CHECK (state IN ('installed', 'enabled', 'disabled')),
    source_root TEXT NOT NULL CHECK (length(btrim(source_root)) > 0 AND source_root = btrim(source_root)),
    manifest_path TEXT NOT NULL CHECK (length(btrim(manifest_path)) > 0 AND manifest_path = btrim(manifest_path)),
    installed_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);
CREATE INDEX plugin_lifecycle_state_idx ON plugin_lifecycle(state, plugin_id);

CREATE TABLE settings (
    scope_type TEXT COLLATE "C" NOT NULL CHECK (length(btrim(scope_type)) > 0 AND scope_type = btrim(scope_type)),
    scope_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(scope_id)) > 0 AND scope_id = btrim(scope_id)),
    key TEXT COLLATE "C" NOT NULL CHECK (length(btrim(key)) > 0 AND key = btrim(key)),
    value_json TEXT NOT NULL CHECK (value_json::jsonb IS NOT NULL),
    created_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    PRIMARY KEY (scope_type, scope_id, key)
);
CREATE INDEX settings_scope_idx ON settings(scope_type, scope_id);
