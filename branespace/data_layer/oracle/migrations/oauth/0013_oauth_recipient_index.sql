-- Exact denial evidence, maintained atomically by the admitted event writer.
-- Backfill runs once under migration custody; ordinary reads never scan history.
-- Recompile the exact EVENTS-dependent guards within the same DDL receipt.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_resource_identity VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type=''kernel.agent_tool.catalog.reserved'' THEN JSON_VALUE(payload_json, ''$.operation_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) WHEN event_type=''kernel.agent_tool.invocation.reserved'' THEN JSON_VALUE(payload_json, ''$.invocation_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_resource_lookup_idx ON events (event_type, oauth_resource_identity)
/
CREATE TABLE oauth_recipient_rejections (
    binding_digest VARCHAR2(71 BYTE) NOT NULL CHECK (LENGTH(binding_digest)=71),
    source_event_id VARCHAR2(512 BYTE) NOT NULL REFERENCES events(id),
    PRIMARY KEY (binding_digest, source_event_id)
)
/
INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id)
SELECT binding_digest, source_event_id FROM (
    SELECT JSON_VALUE(p.payload_json, '$.record.authority_scope.authorization_binding_digest.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR) AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.catalog.reserved'
        AND p.oauth_resource_identity=JSON_VALUE(e.payload_json, '$.operation_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR)
    WHERE e.event_type='kernel.agent_tool.catalog.rejected' AND JSON_VALUE(e.payload_json, '$.diagnostic_code.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR)='credential_reflection_blocked'
    UNION ALL
    SELECT JSON_VALUE(p.payload_json, '$.record.approved_record.authorization_binding_digest.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR) AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.invocation.reserved'
        AND p.oauth_resource_identity=JSON_VALUE(e.payload_json, '$.invocation_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR)
    WHERE e.event_type='kernel.agent_tool.invocation.settled' AND JSON_VALUE(e.payload_json, '$.diagnostic_code.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR)='credential_reflection_blocked'
    UNION ALL
    SELECT JSON_VALUE(e.payload_json, '$.authorization_binding_digest.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR) AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.agent_tool.recipient_acceptance.invalidated'
    UNION ALL
    SELECT JSON_VALUE(e.payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR) AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.capability.invocation.traced'
        AND JSON_VALUE(e.payload_json, '$.protected_resource_invocation.settlement.diagnostic_code.stringOnly()' RETURNING VARCHAR2(71) NULL ON ERROR)='credential_reflection_blocked'
) rejected WHERE binding_digest IS NOT NULL
/
CREATE TRIGGER oauth_recipient_append_only BEFORE UPDATE OR DELETE ON oauth_recipient_rejections
BEGIN RAISE_APPLICATION_ERROR(-20024, 'OAuth recipient rejection evidence is append-only'); END;
/
CREATE TRIGGER ORACLE_CHANGED_8DEE049BB3ED BEFORE INSERT OR UPDATE OR DELETE ON OAUTH_RECIPIENT_REJECTIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
