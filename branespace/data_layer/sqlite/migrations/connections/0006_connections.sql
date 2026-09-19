CREATE TABLE connections (
    connection_id TEXT PRIMARY KEY CHECK (
        typeof(connection_id) = 'text'
        AND length(connection_id) = 37
        AND substr(connection_id, 1, 5) = 'conn_'
        AND substr(connection_id, 6) NOT GLOB '*[^0123456789abcdef]*'
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(display_name) > 0
        AND display_name = trim(display_name)
    ),
    connection_type_id TEXT NOT NULL CHECK (
        typeof(connection_type_id) = 'text'
        AND length(connection_type_id) > 0
        AND connection_type_id = trim(connection_type_id)
    ),
    declaring_plugin_id TEXT NOT NULL CHECK (
        typeof(declaring_plugin_id) = 'text'
        AND length(declaring_plugin_id) > 0
        AND declaring_plugin_id = trim(declaring_plugin_id)
    ),
    connection_type_digest TEXT NOT NULL CHECK (
        typeof(connection_type_digest) = 'text'
        AND length(connection_type_digest) = 71
        AND substr(connection_type_digest, 1, 7) = 'sha256:'
        AND substr(connection_type_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    settings_json TEXT NOT NULL CHECK (
        typeof(settings_json) = 'text'
        AND CASE
            WHEN json_valid(settings_json)
            THEN json_type(settings_json) = 'object'
            ELSE 0
        END
    ),
    secret_refs_json TEXT NOT NULL CHECK (
        typeof(secret_refs_json) = 'text'
        AND CASE
            WHEN json_valid(secret_refs_json)
            THEN json_type(secret_refs_json) = 'object'
            ELSE 0
        END
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND length(created_at) > 0
        AND created_at = trim(created_at)
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND length(updated_at) > 0
        AND updated_at = trim(updated_at)
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    disabled_at TEXT CHECK (
        disabled_at IS NULL
        OR (
            typeof(disabled_at) = 'text'
            AND length(disabled_at) > 0
            AND disabled_at = trim(disabled_at)
            AND disabled_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND length(deleted_at) > 0
            AND deleted_at = trim(deleted_at)
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (updated_at >= created_at),
    CHECK (disabled_at IS NULL OR disabled_at >= created_at),
    CHECK (disabled_at IS NULL OR updated_at >= disabled_at),
    CHECK (deleted_at IS NULL OR deleted_at >= created_at),
    CHECK (deleted_at IS NULL OR updated_at >= deleted_at)
);

CREATE INDEX connections_type_status_idx
ON connections (connection_type_id, status);

CREATE TABLE connection_defaults (
    connection_type_id TEXT PRIMARY KEY CHECK (
        typeof(connection_type_id) = 'text'
        AND length(connection_type_id) > 0
        AND connection_type_id = trim(connection_type_id)
    ),
    connection_id TEXT NOT NULL REFERENCES connections(connection_id),
    set_at TEXT NOT NULL CHECK (
        typeof(set_at) = 'text'
        AND length(set_at) > 0
        AND set_at = trim(set_at)
        AND set_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    )
);

CREATE TRIGGER connections_lifecycle_insert_check
BEFORE INSERT ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND (NEW.disabled_at IS NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;

CREATE TRIGGER connections_lifecycle_update_check
BEFORE UPDATE ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND (NEW.disabled_at IS NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;
