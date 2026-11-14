-- Exact operation locators; full typed predicates and canonical decoding remain.
ALTER TABLE events ADD COLUMN correlation_move_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.move_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.move_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_move_id ON events(correlation_move_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_invocation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.invocation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.invocation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_invocation_id ON events(correlation_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_run_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.run_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.run_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_run_id ON events(correlation_run_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_operation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.operation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.operation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_operation_id ON events(correlation_operation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_parent_operation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.parent_operation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.parent_operation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_parent_operation_id ON events(correlation_parent_operation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_capability_name BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.capability_name')),256)) END END) STORED
/
CREATE INDEX events_correlation_capability_name ON events(correlation_capability_name,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_agent_run_invocation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.agent_run_invocation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.agent_run_invocation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_agent_run_invocation_id ON events(correlation_agent_run_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_child_model_invocation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.child_model_invocation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.child_model_invocation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_child_model_invocation_id ON events(correlation_child_model_invocation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_turn_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.turn_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_turn_id ON events(correlation_turn_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_conversation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.conversation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_conversation_id ON events(correlation_conversation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_brane_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.brane_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.brane_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_brane_id ON events(correlation_brane_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_relation_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.relation_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.relation_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_relation_id ON events(correlation_relation_id,event_type,sequence)
/
ALTER TABLE events ADD COLUMN correlation_source_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.source_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.source_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_source_id ON events(correlation_source_id,event_type,sequence)
/

-- Status history is keyed to one failure, including repeated facts.
ALTER TABLE events ADD COLUMN correlation_failure_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.failure_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.failure_id')),256)) END END) STORED
/
CREATE INDEX events_correlation_failure_id ON events(correlation_failure_id,event_type,sequence)
/

-- Owner recovery looks up one exact operation scope, not all active issues.
ALTER TABLE operational_failures ADD COLUMN scope_operation BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.observation.operation')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.observation.operation')),256)) END END) STORED
/
ALTER TABLE operational_failures ADD COLUMN scope_scope_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.observation.scope_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.observation.scope_id')),256)) END END) STORED
/
ALTER TABLE operational_failures ADD COLUMN scope_plugin_id BINARY(32) GENERATED ALWAYS AS (CASE WHEN JSON_VALID(payload_json)=1 THEN CASE WHEN JSON_TYPE(JSON_EXTRACT(payload_json,'$.observation.plugin_id')) COLLATE utf8mb4_0900_bin='STRING' THEN UNHEX(SHA2(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.observation.plugin_id')),256)) END END) STORED
/
CREATE INDEX operational_scope_page ON operational_failures(active,scope_operation,scope_scope_id,scope_plugin_id,failure_id)
/

-- Include settled approvals in the exact Run inventory without scanning other Runs.
CREATE INDEX tool_approvals_run_lookup ON agent_tool_operation_approvals(run_id,approval_id)
/

-- Projection-only turn changes invalidate the settled worker closure prefix.
ALTER TABLE worker_wake_state ADD COLUMN turn_projection_revision BIGINT DEFAULT 0 NOT NULL
/
CREATE TABLE turn_projection_changes(turn_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin PRIMARY KEY,revision BIGINT NOT NULL)
/
CREATE INDEX turn_projection_change_revision ON turn_projection_changes(revision,turn_id)
/
CREATE INDEX turn_worker_state_lookup ON conversation_agent_turns(state,turn_id)
/
CREATE TRIGGER turn_projection_changed_i AFTER INSERT ON conversation_agent_turns FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT turn_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO turn_projection_changes VALUES(CASE WHEN CHAR_LENGTH(NEW.turn_id)=36 THEN NEW.turn_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER turn_projection_changed_u AFTER UPDATE ON conversation_agent_turns FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT turn_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO turn_projection_changes VALUES(CASE WHEN CHAR_LENGTH(OLD.turn_id)=36 THEN OLD.turn_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; INSERT INTO turn_projection_changes VALUES(CASE WHEN CHAR_LENGTH(NEW.turn_id)=36 THEN NEW.turn_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER turn_projection_changed_d AFTER DELETE ON conversation_agent_turns FOR EACH ROW BEGIN DECLARE revision_value BIGINT; UPDATE worker_wake_state SET turn_projection_revision=turn_projection_revision+1 WHERE singleton=1 AND turn_projection_revision<9223372036854775807; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Worker change clock is unavailable'; END IF; SELECT turn_projection_revision INTO revision_value FROM worker_wake_state WHERE singleton=1; INSERT INTO turn_projection_changes VALUES(CASE WHEN CHAR_LENGTH(OLD.turn_id)=36 THEN OLD.turn_id ELSE '#' END,revision_value) ON DUPLICATE KEY UPDATE revision=revision_value; END
/
CREATE TRIGGER mysql_changed_907bfc7eac17d9df BEFORE INSERT ON turn_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f933e7ac62aca504 BEFORE UPDATE ON turn_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a000a18f9cbf52c7 BEFORE DELETE ON turn_projection_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/

ALTER TABLE events ADD COLUMN permission_coordinate BINARY(32) GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.permission.granted','kernel.permission.revoked') AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL THEN UNHEX(SHA2(CONCAT(OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END)),256)) END) STORED
/
CREATE INDEX events_permission_exact ON events(permission_coordinate,event_type,sequence)
/

ALTER TABLE events ADD COLUMN scoped_permission_coordinate BINARY(32) GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL THEN UNHEX(SHA2(CONCAT(OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.capability_name')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.risk_class')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) END),OCTET_LENGTH((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) END)),':',(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) END)),256)) END) STORED
/
CREATE INDEX events_scoped_permission_exact ON events(scoped_permission_coordinate,event_type,sequence)
/
