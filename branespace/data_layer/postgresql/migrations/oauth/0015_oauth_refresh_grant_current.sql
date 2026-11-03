-- Exact OAuth refresh-maintenance permission event coordinates.
-- Current and historical-prefix reads validate the canonical event body independently.
ALTER TABLE events ADD COLUMN oauth_refresh_scope_digest TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN source='kernel.permissions' AND event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (payload_json::jsonb ->> 'caller_plugin_id') COLLATE "C"='ai.branespace.core.connections' AND (payload_json::jsonb ->> 'capability_name') COLLATE "C"='connection.authorization.oauth.token.refresh' AND (payload_json::jsonb ->> 'risk_class') COLLATE "C"='critical' AND (payload_json::jsonb ->> 'authority_scope_schema_id') COLLATE "C"='connection.authorization.oauth.refresh_maintenance.scope.v1' AND jsonb_typeof(payload_json::jsonb -> 'authority_scope_digest')='string' AND length((payload_json::jsonb ->> 'authority_scope_digest') COLLATE "C")<=71 THEN (payload_json::jsonb ->> 'authority_scope_digest') COLLATE "C" END) STORED;

CREATE INDEX oauth_refresh_scope_current_idx ON events (oauth_refresh_scope_digest,sequence);

