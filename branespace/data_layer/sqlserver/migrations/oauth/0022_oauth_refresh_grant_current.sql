-- Exact OAuth refresh-maintenance permission event coordinates.
-- Current and historical-prefix reads validate the canonical event body independently.
ALTER TABLE events ADD oauth_refresh_scope_digest AS (CASE WHEN source='kernel.permissions' AND event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND JSON_VALUE(payload_json, '$.caller_plugin_id')='ai.branespace.core.connections' AND JSON_VALUE(payload_json, '$.capability_name')='connection.authorization.oauth.token.refresh' AND JSON_VALUE(payload_json, '$.risk_class')='critical' AND JSON_VALUE(payload_json, '$.authority_scope_schema_id')='connection.authorization.oauth.refresh_maintenance.scope.v1' AND DATALENGTH(JSON_VALUE(payload_json, '$.authority_scope_digest'))<=142 THEN CONVERT(nvarchar(71),JSON_VALUE(payload_json, '$.authority_scope_digest')) END) PERSISTED
/
CREATE INDEX oauth_refresh_scope_current_idx ON events (oauth_refresh_scope_digest,sequence)
/
