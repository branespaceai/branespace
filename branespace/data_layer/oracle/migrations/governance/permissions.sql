-- Kernel-owned capability permission projections; canonical facts remain in events.
CREATE TABLE permission_grants (
    coordinate_key RAW(32) PRIMARY KEY,
    caller_key RAW(32) NOT NULL,
    capability_key RAW(32) NOT NULL,
    scope_key RAW(32) NOT NULL,
    caller_plugin_id CLOB NOT NULL,
    capability_name CLOB NOT NULL,
    risk_class VARCHAR2(32 BYTE) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by CLOB,
    granted_at VARCHAR2(24 BYTE) NOT NULL,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by CLOB,
    revoked_at VARCHAR2(24 BYTE),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX permission_grants_caller_idx ON permission_grants (caller_key, status)
/
CREATE INDEX permission_grants_capability_idx ON permission_grants (capability_key, status)
/
CREATE INDEX permission_grants_scope_idx ON permission_grants (scope_key, status)
/
CREATE TABLE scoped_permission_grants (
    coordinate_key RAW(32) PRIMARY KEY,
    caller_key RAW(32) NOT NULL,
    capability_key RAW(32) NOT NULL,
    scope_key RAW(32) NOT NULL,
    caller_plugin_id CLOB NOT NULL,
    capability_name CLOB NOT NULL,
    risk_class VARCHAR2(32 BYTE) NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id CLOB NOT NULL,
    authority_scope_digest VARCHAR2(71 BYTE) NOT NULL,
    authority_scope_json CLOB NOT NULL CHECK (authority_scope_json IS JSON STRICT),
    granted_by CLOB,
    granted_at VARCHAR2(24 BYTE) NOT NULL,
    status VARCHAR2(7 BYTE) NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by CLOB,
    revoked_at VARCHAR2(24 BYTE),
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX scoped_permission_grants_caller_idx ON scoped_permission_grants (caller_key, status)
/
CREATE INDEX scoped_permission_grants_capability_idx ON scoped_permission_grants (capability_key, status)
/
CREATE INDEX scoped_permission_grants_scope_idx ON scoped_permission_grants (scope_key, status)
/
