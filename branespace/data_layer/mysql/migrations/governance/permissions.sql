-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id LONGTEXT NOT NULL,
    capability_name LONGTEXT NOT NULL,
    risk_class VARCHAR(32) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by LONGTEXT,
    granted_at VARCHAR(24) NOT NULL,
    status VARCHAR(7) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by LONGTEXT,
    revoked_at VARCHAR(24),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX permission_grants_caller_idx ON permission_grants (caller_key,
    status)
/
CREATE INDEX permission_grants_capability_idx ON permission_grants (capability_key,
    status)
/
CREATE INDEX permission_grants_scope_idx ON permission_grants (scope_key,
    status)
/
CREATE TABLE scoped_permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id LONGTEXT NOT NULL,
    capability_name LONGTEXT NOT NULL,
    risk_class VARCHAR(32) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id LONGTEXT NOT NULL,
    authority_scope_digest VARCHAR(71) NOT NULL,
    authority_scope_json LONGTEXT NOT NULL CHECK (JSON_VALID(authority_scope_json)=1),
    granted_by LONGTEXT,
    granted_at VARCHAR(24) NOT NULL,
    status VARCHAR(7) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by LONGTEXT,
    revoked_at VARCHAR(24),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX scoped_permission_grants_caller_idx ON scoped_permission_grants (caller_key,
    status)
/
CREATE INDEX scoped_permission_grants_capability_idx ON scoped_permission_grants (capability_key,
    status)
/
CREATE INDEX scoped_permission_grants_scope_idx ON scoped_permission_grants (scope_key,
    status)
/
