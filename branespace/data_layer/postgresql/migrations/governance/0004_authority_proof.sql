-- Existing authority projections. Kernel services append canonical lifecycle facts
-- in the same serialized session. This does not relocate local credential vaults.
CREATE TABLE permission_grants (
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(caller_plugin_id)) > 0 AND caller_plugin_id = btrim(caller_plugin_id)),
    capability_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(capability_name)) > 0 AND capability_name = btrim(capability_name)),
    risk_class TEXT COLLATE "C" NOT NULL CHECK (risk_class IN ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by TEXT CHECK (granted_by IS NULL OR (length(btrim(granted_by)) > 0 AND granted_by = btrim(granted_by))),
    granted_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') CHECK (length(btrim(granted_at)) > 0 AND granted_at = btrim(granted_at)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (revoked_by IS NULL OR (length(btrim(revoked_by)) > 0 AND revoked_by = btrim(revoked_by))),
    revoked_at TEXT CHECK (revoked_at IS NULL OR (length(btrim(revoked_at)) > 0 AND revoked_at = btrim(revoked_at))),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class),
    CHECK ((status = 'active' AND revoked_by IS NULL AND revoked_at IS NULL) OR (status = 'revoked' AND revoked_at IS NOT NULL))
);
CREATE INDEX permission_grants_capability_idx ON permission_grants(capability_name, risk_class);
CREATE INDEX permission_grants_status_idx ON permission_grants(status, capability_name, risk_class);

CREATE TABLE scoped_permission_grants (
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(caller_plugin_id)) > 0 AND caller_plugin_id = btrim(caller_plugin_id)),
    capability_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(capability_name)) > 0 AND capability_name = btrim(capability_name)),
    risk_class TEXT COLLATE "C" NOT NULL CHECK (risk_class IN ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(authority_scope_schema_id)) > 0 AND authority_scope_schema_id = btrim(authority_scope_schema_id)),
    authority_scope_json TEXT NOT NULL CHECK (jsonb_typeof(authority_scope_json::jsonb) = 'object'),
    authority_scope_digest TEXT COLLATE "C" NOT NULL CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    granted_by TEXT CHECK (granted_by IS NULL OR (length(btrim(granted_by)) > 0 AND granted_by = btrim(granted_by))),
    granted_at TEXT NOT NULL DEFAULT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') CHECK (length(btrim(granted_at)) > 0 AND granted_at = btrim(granted_at)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (revoked_by IS NULL OR (length(btrim(revoked_by)) > 0 AND revoked_by = btrim(revoked_by))),
    revoked_at TEXT CHECK (revoked_at IS NULL OR (length(btrim(revoked_at)) > 0 AND revoked_at = btrim(revoked_at))),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest),
    CHECK ((status = 'active' AND revoked_by IS NULL AND revoked_at IS NULL) OR (status = 'revoked' AND revoked_at IS NOT NULL))
);
CREATE INDEX scoped_permission_grants_status_idx ON scoped_permission_grants(status, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest);

CREATE TABLE connections (
    connection_id TEXT COLLATE "C" PRIMARY KEY CHECK (connection_id ~ '^conn_[0-9a-f]{32}$'),
    display_name TEXT COLLATE "C" NOT NULL CHECK (length(btrim(display_name)) > 0 AND display_name = btrim(display_name)),
    connection_type_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(connection_type_id)) > 0 AND connection_type_id = btrim(connection_type_id)),
    declaring_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(btrim(declaring_plugin_id)) > 0 AND declaring_plugin_id = btrim(declaring_plugin_id)),
    connection_type_digest TEXT COLLATE "C" NOT NULL CHECK (connection_type_digest ~ '^sha256:[0-9a-f]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    settings_json TEXT NOT NULL CHECK (jsonb_typeof(settings_json::jsonb) = 'object'),
    secret_refs_json TEXT NOT NULL CHECK (jsonb_typeof(secret_refs_json::jsonb) = 'object'),
    created_at TEXT NOT NULL CHECK (created_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    updated_at TEXT NOT NULL CHECK (updated_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    disabled_at TEXT CHECK (disabled_at IS NULL OR disabled_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    deleted_at TEXT CHECK (deleted_at IS NULL OR deleted_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'),
    CHECK (updated_at >= created_at),
    CHECK (disabled_at IS NULL OR (disabled_at >= created_at AND updated_at >= disabled_at)),
    CHECK (deleted_at IS NULL OR (deleted_at >= created_at AND updated_at >= deleted_at)),
    CHECK ((status = 'active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status = 'disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at IS NOT NULL))
);
CREATE INDEX connections_type_status_idx ON connections(connection_type_id, status);

CREATE TABLE connection_defaults (
    connection_type_id TEXT COLLATE "C" PRIMARY KEY CHECK (length(btrim(connection_type_id)) > 0 AND connection_type_id = btrim(connection_type_id)),
    connection_id TEXT COLLATE "C" NOT NULL REFERENCES connections(connection_id),
    set_at TEXT NOT NULL CHECK (set_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$')
);
