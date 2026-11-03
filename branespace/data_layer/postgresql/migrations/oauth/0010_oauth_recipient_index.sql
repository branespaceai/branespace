-- Exact denial evidence, maintained atomically by the admitted event writer.
-- Backfill runs once under migration custody; ordinary reads never scan history.
ALTER TABLE events ADD COLUMN oauth_resource_identity TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (payload_json::jsonb #>> '{operation_id}') COLLATE "C" WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (payload_json::jsonb #>> '{invocation_id}') COLLATE "C" END) STORED;

CREATE INDEX oauth_resource_lookup_idx ON events (event_type, oauth_resource_identity);

CREATE TABLE oauth_recipient_rejections (
    binding_digest TEXT NOT NULL CHECK (length(binding_digest)=71),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    PRIMARY KEY (binding_digest, source_event_id)
);

INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id)
SELECT binding_digest, source_event_id FROM (
    SELECT (p.payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C" AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.catalog.reserved'
        AND p.oauth_resource_identity=(e.payload_json::jsonb #>> '{operation_id}') COLLATE "C"
    WHERE e.event_type='kernel.agent_tool.catalog.rejected' AND (e.payload_json::jsonb #>> '{diagnostic_code}') COLLATE "C"='credential_reflection_blocked'
    UNION ALL
    SELECT (p.payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C" AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.invocation.reserved'
        AND p.oauth_resource_identity=(e.payload_json::jsonb #>> '{invocation_id}') COLLATE "C"
    WHERE e.event_type='kernel.agent_tool.invocation.settled' AND (e.payload_json::jsonb #>> '{diagnostic_code}') COLLATE "C"='credential_reflection_blocked'
    UNION ALL
    SELECT (e.payload_json::jsonb #>> '{authorization_binding_digest}') COLLATE "C" AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.agent_tool.recipient_acceptance.invalidated'
    UNION ALL
    SELECT (e.payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C" AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.capability.invocation.traced'
        AND (e.payload_json::jsonb #>> '{protected_resource_invocation,settlement,diagnostic_code}') COLLATE "C"='credential_reflection_blocked'
) rejected WHERE binding_digest IS NOT NULL;

CREATE TRIGGER oauth_recipient_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON oauth_recipient_rejections
FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();

