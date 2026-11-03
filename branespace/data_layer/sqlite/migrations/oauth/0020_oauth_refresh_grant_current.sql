-- Exact OAuth refresh-maintenance permission event coordinates.
-- Current and historical-prefix reads validate the canonical event body independently.
ALTER TABLE events ADD COLUMN oauth_refresh_scope_digest TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN source='kernel.permissions' AND event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND json_extract(payload_json, '$.caller_plugin_id')='ai.branespace.core.connections' AND json_extract(payload_json, '$.capability_name')='connection.authorization.oauth.token.refresh' AND json_extract(payload_json, '$.risk_class')='critical' AND json_extract(payload_json, '$.authority_scope_schema_id')='connection.authorization.oauth.refresh_maintenance.scope.v1' AND json_type(payload_json, '$.authority_scope_digest')='text' AND length(json_extract(payload_json, '$.authority_scope_digest'))<=71 THEN json_extract(payload_json, '$.authority_scope_digest') END) VIRTUAL;

CREATE INDEX oauth_refresh_scope_current_idx ON events (oauth_refresh_scope_digest,sequence);

