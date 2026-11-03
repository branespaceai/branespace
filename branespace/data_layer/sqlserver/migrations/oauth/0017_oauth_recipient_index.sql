-- Exact denial evidence, maintained atomically by the admitted event writer.
-- Backfill runs once under migration custody; ordinary reads never scan history.
ALTER TABLE events ADD oauth_resource_identity AS (CASE WHEN DATALENGTH(CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN JSON_VALUE(payload_json, '$.operation_id') WHEN event_type='kernel.agent_tool.invocation.reserved' THEN JSON_VALUE(payload_json, '$.invocation_id') END)<=72 THEN CONVERT(nvarchar(36),CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN JSON_VALUE(payload_json, '$.operation_id') WHEN event_type='kernel.agent_tool.invocation.reserved' THEN JSON_VALUE(payload_json, '$.invocation_id') END) END) PERSISTED
/
CREATE INDEX oauth_resource_lookup_idx ON events (event_type, oauth_resource_identity)
/
CREATE TABLE oauth_recipient_rejections (
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(binding_digest)=142),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES events(id),
    PRIMARY KEY NONCLUSTERED (binding_digest, source_event_id)
)
/
INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id)
SELECT binding_digest, source_event_id FROM (
    SELECT JSON_VALUE(p.payload_json, '$.record.authority_scope.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.catalog.reserved'
        AND p.oauth_resource_identity=JSON_VALUE(e.payload_json, '$.operation_id')
    WHERE e.event_type='kernel.agent_tool.catalog.rejected' AND JSON_VALUE(e.payload_json, '$.diagnostic_code')='credential_reflection_blocked'
    UNION ALL
    SELECT JSON_VALUE(p.payload_json, '$.record.approved_record.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.invocation.reserved'
        AND p.oauth_resource_identity=JSON_VALUE(e.payload_json, '$.invocation_id')
    WHERE e.event_type='kernel.agent_tool.invocation.settled' AND JSON_VALUE(e.payload_json, '$.diagnostic_code')='credential_reflection_blocked'
    UNION ALL
    SELECT JSON_VALUE(e.payload_json, '$.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.agent_tool.recipient_acceptance.invalidated'
    UNION ALL
    SELECT JSON_VALUE(e.payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest') AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.capability.invocation.traced'
        AND JSON_VALUE(e.payload_json, '$.protected_resource_invocation.settlement.diagnostic_code')='credential_reflection_blocked'
) rejected WHERE binding_digest IS NOT NULL
/
CREATE TRIGGER oauth_recipient_append_only ON oauth_recipient_rejections INSTEAD OF UPDATE,DELETE
AS BEGIN THROW 50024,'OAuth recipient rejection evidence is append-only',1; END
/
CREATE TRIGGER core_changed_b0f76f21b21ac78b ON oauth_recipient_rejections AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
