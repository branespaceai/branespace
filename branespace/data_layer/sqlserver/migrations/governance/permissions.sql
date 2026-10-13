CREATE TABLE permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    risk_class nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    granted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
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
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    risk_class nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(authority_scope_json,VALUE)=1),
    granted_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    granted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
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
