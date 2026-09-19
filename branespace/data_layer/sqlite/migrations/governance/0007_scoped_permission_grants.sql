CREATE TABLE scoped_permission_grants (
    caller_plugin_id TEXT NOT NULL CHECK (
        typeof(caller_plugin_id) = 'text'
        AND length(trim(caller_plugin_id)) > 0
        AND caller_plugin_id = trim(caller_plugin_id)
    ),
    capability_name TEXT NOT NULL CHECK (
        typeof(capability_name) = 'text'
        AND length(trim(capability_name)) > 0
        AND capability_name = trim(capability_name)
    ),
    risk_class TEXT NOT NULL CHECK (
        risk_class IN (
            'low',
            'medium',
            'high',
            'critical',
            'physical.observe',
            'physical.simulate',
            'physical.actuate',
            'physical.emergency_stop'
        )
    ),
    authority_scope_schema_id TEXT NOT NULL CHECK (
        typeof(authority_scope_schema_id) = 'text'
        AND length(trim(authority_scope_schema_id)) > 0
        AND authority_scope_schema_id = trim(authority_scope_schema_id)
    ),
    authority_scope_json TEXT NOT NULL CHECK (
        typeof(authority_scope_json) = 'text'
        AND CASE
            WHEN json_valid(authority_scope_json)
            THEN json_type(authority_scope_json) = 'object'
            ELSE 0
        END
    ),
    authority_scope_digest TEXT NOT NULL CHECK (
        typeof(authority_scope_digest) = 'text'
        AND length(authority_scope_digest) = 71
        AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        AND substr(authority_scope_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    granted_by TEXT CHECK (
        granted_by IS NULL
        OR (
            typeof(granted_by) = 'text'
            AND length(granted_by) > 0
            AND granted_by = trim(granted_by)
        )
    ),
    granted_at TEXT NOT NULL CHECK (
        typeof(granted_at) = 'text'
        AND length(trim(granted_at)) > 0
        AND granted_at = trim(granted_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status TEXT NOT NULL
        DEFAULT 'active'
        CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (
        revoked_by IS NULL
        OR (
            typeof(revoked_by) = 'text'
            AND length(revoked_by) > 0
            AND revoked_by = trim(revoked_by)
        )
    ),
    revoked_at TEXT CHECK (
        revoked_at IS NULL
        OR (
            typeof(revoked_at) = 'text'
            AND length(trim(revoked_at)) > 0
            AND revoked_at = trim(revoked_at)
        )
    ),
    PRIMARY KEY (
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest
    )
);

CREATE INDEX scoped_permission_grants_status_idx
ON scoped_permission_grants (
    status,
    capability_name,
    risk_class,
    authority_scope_schema_id,
    authority_scope_digest
);

CREATE TRIGGER scoped_permission_grants_lifecycle_insert_check
BEFORE INSERT ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;

CREATE TRIGGER scoped_permission_grants_lifecycle_update_check
BEFORE UPDATE ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;
