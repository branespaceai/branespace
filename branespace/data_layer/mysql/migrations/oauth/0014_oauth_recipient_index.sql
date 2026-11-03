-- Exact denial evidence, maintained atomically by the admitted event writer.
-- Backfill runs once under migration custody; ordinary reads never scan history.
ALTER TABLE events ADD oauth_resource_identity VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN CHAR_LENGTH(CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END) END)<=36 THEN CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END) END END) VIRTUAL
/
CREATE INDEX oauth_resource_lookup_idx ON events (event_type, oauth_resource_identity)
/
CREATE TABLE oauth_recipient_rejections (
    binding_digest VARCHAR(71) NOT NULL CHECK (CHAR_LENGTH(binding_digest)=71),
    source_event_id VARCHAR(512) NOT NULL,
    PRIMARY KEY (binding_digest, source_event_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id)
SELECT binding_digest, source_event_id FROM (
    SELECT (CASE WHEN (JSON_TYPE(JSON_EXTRACT(p.payload_json, '$.record.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(p.payload_json, '$.record.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.catalog.reserved'
        AND p.oauth_resource_identity=(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END)
    WHERE e.event_type='kernel.agent_tool.catalog.rejected' AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.diagnostic_code')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.diagnostic_code')) COLLATE utf8mb4_0900_bin) END)='credential_reflection_blocked'
    UNION ALL
    SELECT (CASE WHEN (JSON_TYPE(JSON_EXTRACT(p.payload_json, '$.record.approved_record.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(p.payload_json, '$.record.approved_record.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) AS binding_digest, e.id AS source_event_id
    FROM events e JOIN events p ON p.event_type='kernel.agent_tool.invocation.reserved'
        AND p.oauth_resource_identity=(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)
    WHERE e.event_type='kernel.agent_tool.invocation.settled' AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.diagnostic_code')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.diagnostic_code')) COLLATE utf8mb4_0900_bin) END)='credential_reflection_blocked'
    UNION ALL
    SELECT (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.agent_tool.recipient_acceptance.invalidated'
    UNION ALL
    SELECT (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) AS binding_digest, e.id AS source_event_id
    FROM events e WHERE e.event_type='kernel.capability.invocation.traced'
        AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.protected_resource_invocation.settlement.diagnostic_code')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.protected_resource_invocation.settlement.diagnostic_code')) COLLATE utf8mb4_0900_bin) END)='credential_reflection_blocked'
) rejected WHERE binding_digest IS NOT NULL
/
CREATE TRIGGER oauth_recipient_no_update BEFORE UPDATE ON oauth_recipient_rejections FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='OAuth recipient rejection evidence is append-only'; END
/
CREATE TRIGGER oauth_recipient_no_delete BEFORE DELETE ON oauth_recipient_rejections FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='OAuth recipient rejection evidence is append-only'; END
/
CREATE TRIGGER mysql_changed_5cdd087818ac9f28 BEFORE INSERT ON oauth_recipient_rejections FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_aafba0c4b3605571 BEFORE UPDATE ON oauth_recipient_rejections FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_aaae1410a2713194 BEFORE DELETE ON oauth_recipient_rejections FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
