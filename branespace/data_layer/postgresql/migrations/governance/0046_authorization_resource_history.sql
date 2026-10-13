-- Canonical lookups, not a mutable resource lease. Duplicates remain replayable.
CREATE INDEX authorization_catalog_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_tool_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_direct_resource_history
    ON events(event_type, ((payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_invocation_history
    ON events(event_type, ((payload_json::jsonb ->> 'invocation_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'invocation_id') COLLATE "C") IS NOT NULL;
