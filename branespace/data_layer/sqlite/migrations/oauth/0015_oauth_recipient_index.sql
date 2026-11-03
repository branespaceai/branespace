-- Exact denial evidence, maintained atomically by the admitted event writer.
-- Backfill runs once under migration custody; ordinary reads never scan history.
ALTER TABLE events ADD COLUMN oauth_resource_identity TEXT GENERATED ALWAYS AS (CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN json_extract(payload_json, '$.operation_id') WHEN event_type='kernel.agent_tool.invocation.reserved' THEN json_extract(payload_json, '$.invocation_id') END) VIRTUAL;

CREATE INDEX oauth_resource_lookup_idx ON events (event_type, oauth_resource_identity);

CREATE TABLE oauth_recipient_rejections (
    binding_digest TEXT NOT NULL CHECK (length(binding_digest)=71),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    PRIMARY KEY (binding_digest, source_event_id)
);

INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id)
SELECT binding_digest, source_event_id FROM (
    SELECT json_extract(p.payload_json, '$.record.authority_scope.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.catalog.reserved'
        AND p.oauth_resource_identity=json_extract(e.payload_json, '$.operation_id')
    WHERE e.event_type='kernel.agent_tool.catalog.rejected' AND json_extract(e.payload_json, '$.diagnostic_code')='credential_reflection_blocked'
    UNION ALL
    SELECT json_extract(p.payload_json, '$.record.approved_record.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.invocation.reserved'
        AND p.oauth_resource_identity=json_extract(e.payload_json, '$.invocation_id')
    WHERE e.event_type='kernel.agent_tool.invocation.settled' AND json_extract(e.payload_json, '$.diagnostic_code')='credential_reflection_blocked'
    UNION ALL
    SELECT json_extract(e.payload_json, '$.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.agent_tool.recipient_acceptance.invalidated'
    UNION ALL
    SELECT json_extract(e.payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.capability.invocation.traced'
        AND json_extract(e.payload_json, '$.protected_resource_invocation.settlement.diagnostic_code')='credential_reflection_blocked'
) rejected WHERE binding_digest IS NOT NULL;

CREATE TRIGGER oauth_recipient_no_update BEFORE UPDATE ON oauth_recipient_rejections
BEGIN SELECT RAISE(ABORT, 'OAuth recipient rejection evidence is append-only'); END;

CREATE TRIGGER oauth_recipient_no_delete BEFORE DELETE ON oauth_recipient_rejections
BEGIN SELECT RAISE(ABORT, 'OAuth recipient rejection evidence is append-only'); END;

