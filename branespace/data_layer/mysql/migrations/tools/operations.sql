-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE agent_tool_operation_approvals (
    approval_id VARCHAR(36) PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    source_model_move_id VARCHAR(36) NOT NULL,
    state VARCHAR(11) NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest VARCHAR(71) NOT NULL,
    record_json LONGTEXT NOT NULL CHECK (JSON_VALID(record_json)=1),
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (approval_id) REFERENCES branes(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (source_model_move_id) REFERENCES moves(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals ((CASE WHEN state IN ('prepared','approved') THEN run_id END))
/
CREATE TRIGGER tool_approval_projection_ins BEFORE INSERT ON agent_tool_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual
    WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.record_json, '$.schema_version')=1 AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.approval_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.source_model_move_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.state AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.revision);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20015,MESSAGE_TEXT='Tool approval projection is inconsistent'; END IF;
END
/
CREATE TRIGGER tool_approval_projection_upd BEFORE UPDATE ON agent_tool_operation_approvals FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual
    WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND JSON_EXTRACT(NEW.record_json, '$.schema_version')=1 AND (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin IN ('agent.run.tool_operation_approval.v1','agent.run.tool_delegated_operation_approval.v1','agent.run.tool_remembered_operation_approval.v1','agent.run.remote_tool_operation_approval.v1','agent.run.typed_tool_remembered_operation_approval.v1') AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.approval_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.approval_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.run_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.run_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.source_model_move_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.source_model_move_id AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.state')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.state AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='number' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.record_json, '$.revision')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.revision);
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20015,MESSAGE_TEXT='Tool approval projection is inconsistent'; END IF;
END
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id VARCHAR(36) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>0),
    state VARCHAR(8) NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json LONGTEXT NOT NULL CHECK (JSON_VALID(content_json)=1),
    content_digest VARCHAR(71) NOT NULL,
    connection_id VARCHAR(37) NOT NULL,
    connection_created_event_id VARCHAR(36) NOT NULL,
    source_binding_digest VARCHAR(71) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (source_brane_id) REFERENCES branes(id),
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id),
    FOREIGN KEY (connection_created_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX tool_invocation_reservation ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.run_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))),
    (CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (JSON_VALUE(payload_json, '$.call_ordinal' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) END))
/
CREATE UNIQUE INDEX tool_invocation_identity ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
CREATE UNIQUE INDEX tool_approval_consumption ON events ((CAST((CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record.approved_record.approval_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
