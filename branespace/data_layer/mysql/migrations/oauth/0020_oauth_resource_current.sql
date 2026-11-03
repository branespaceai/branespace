-- Bounded OAuth resource custody coordinates; canonical events remain authoritative.
-- Only explicit maintenance completes the initial projection; runtime advances its exact head.
ALTER TABLE events ADD oauth_use_kind VARCHAR(10) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_CONTAINS_PATH(payload_json, 'one', '$.invocation_id')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.authorization_binding_digest')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_record')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_digest')=1))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND JSON_CONTAINS_PATH(payload_json, 'one', '$.protected_resource_invocation')=1 THEN 'capability' END) VIRTUAL
/
ALTER TABLE events ADD oauth_use_identity VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END) WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_CONTAINS_PATH(payload_json, 'one', '$.invocation_id')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.authorization_binding_digest')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_record')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_digest')=1))) OR (event_type='kernel.capability.invocation.traced' AND JSON_CONTAINS_PATH(payload_json, 'one', '$.protected_resource_invocation')=1) THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin))<=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END) END) VIRTUAL
/
ALTER TABLE events ADD oauth_use_binding VARCHAR(71) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin))<=71 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.authorization_binding_digest')) COLLATE utf8mb4_0900_bin))<=71 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) WHEN event_type='kernel.capability.invocation.traced' AND JSON_CONTAINS_PATH(payload_json, 'one', '$.protected_resource_invocation')=1 AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_state')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_state')) COLLATE utf8mb4_0900_bin))<=32 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_state')) COLLATE utf8mb4_0900_bin) END)='reserved' THEN (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin))<=71 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')) COLLATE utf8mb4_0900_bin) END) END) VIRTUAL
/
ALTER TABLE events ADD oauth_use_present TINYINT GENERATED ALWAYS AS (CASE WHEN (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (JSON_CONTAINS_PATH(payload_json, 'one', '$.invocation_id')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.authorization_binding_digest')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_record')=1 OR JSON_CONTAINS_PATH(payload_json, 'one', '$.receipt_digest')=1))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND JSON_CONTAINS_PATH(payload_json, 'one', '$.protected_resource_invocation')=1 THEN 'capability' END) IS NOT NULL THEN 1 ELSE 0 END) VIRTUAL
/
CREATE INDEX oauth_use_identity_idx ON events (oauth_use_kind,oauth_use_identity,sequence)
/
CREATE INDEX oauth_use_binding_idx ON events (oauth_use_binding,sequence)
/
CREATE INDEX oauth_use_tail_idx ON events (oauth_use_present,sequence)
/
CREATE TABLE oauth_resource_use_current (
    resource_kind VARCHAR(10) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(resource_kind)<=10),
    resource_id VARCHAR(36) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(resource_id)<=36),
    binding_digest VARCHAR(71) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(binding_digest)<=71),
    reservation_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(reservation_event_id)<=36),
    dispatch_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(dispatch_event_id)<=36),
    terminal_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(terminal_event_id)<=36),
    closure_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(closure_event_id)<=36),
    rejection_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(rejection_event_id)<=36),
    last_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    held_refresh BIGINT NOT NULL CHECK (held_refresh BETWEEN 0 AND 1),
    held_replacement BIGINT NOT NULL CHECK (held_replacement BETWEEN 0 AND 1),
    PRIMARY KEY (resource_kind,resource_id),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (dispatch_event_id) REFERENCES events(id),
    FOREIGN KEY (terminal_event_id) REFERENCES events(id),
    FOREIGN KEY (closure_event_id) REFERENCES events(id),
    FOREIGN KEY (rejection_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement<=held_refresh),
    CHECK (held_refresh=0 OR dispatch_event_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX oauth_use_refresh_idx ON oauth_resource_use_current (binding_digest,held_refresh,resource_kind,resource_id)
/
CREATE INDEX oauth_use_replacement_idx ON oauth_resource_use_current (binding_digest,held_replacement,resource_kind,resource_id)
/
CREATE TABLE oauth_resource_use_bindings (
    binding_digest VARCHAR(71) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(binding_digest)<=71),
    first_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(first_event_id)<=36),
    last_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    last_resource_kind VARCHAR(10) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(last_resource_kind)<=10),
    last_resource_id VARCHAR(36) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(last_resource_id)<=36),
    held_refresh_count BIGINT NOT NULL CHECK (held_refresh_count BETWEEN 0 AND 9223372036854775807),
    held_replacement_count BIGINT NOT NULL CHECK (held_replacement_count BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (binding_digest),
    FOREIGN KEY (first_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (last_resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement_count<=held_refresh_count)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE oauth_resource_use_projection_state (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO oauth_resource_use_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE oauth_resource_use_global (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO oauth_resource_use_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER mysql_changed_8e8c65fb90791738 BEFORE INSERT ON oauth_resource_use_bindings FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6142a7e85e06689e BEFORE UPDATE ON oauth_resource_use_bindings FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c3f178f9e38e3bb8 BEFORE DELETE ON oauth_resource_use_bindings FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_395e0f6d9f772c75 BEFORE INSERT ON oauth_resource_use_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1c975336d5a28e50 BEFORE UPDATE ON oauth_resource_use_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c5bc12c8553d401d BEFORE DELETE ON oauth_resource_use_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_557b8126c47598b2 BEFORE INSERT ON oauth_resource_use_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c19fe277795ddd51 BEFORE UPDATE ON oauth_resource_use_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_d4e1f2e6025f0e5b BEFORE DELETE ON oauth_resource_use_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ee1deb4b8badc75d BEFORE INSERT ON oauth_resource_use_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6bcb8a51749b16ca BEFORE UPDATE ON oauth_resource_use_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ec1b75867c6c2fce BEFORE DELETE ON oauth_resource_use_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
