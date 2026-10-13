-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE origin_attempt_custody (
    custody_id VARCHAR(36) PRIMARY KEY,
    context_id VARCHAR(36) NOT NULL,
    local_principal_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    node_id VARCHAR(36) NOT NULL,
    operation_id VARCHAR(36) NOT NULL,
    attempt_id VARCHAR(36) NOT NULL,
    custody_state VARCHAR(10) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    prepared_event_id VARCHAR(36) NOT NULL UNIQUE,
    source_event_id VARCHAR(36) NOT NULL,
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id),
    FOREIGN KEY (custody_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE conversation_pending_inputs (
    input_id VARCHAR(36) PRIMARY KEY,
    session_id VARCHAR(36) NOT NULL,
    `mode` VARCHAR(5) NOT NULL CHECK (`mode` IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision>0),
    state VARCHAR(11) NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position>0),
    command_object_id VARCHAR(64) NOT NULL,
    request_digest VARCHAR(64) NOT NULL,
    target_turn_id VARCHAR(36),
    turn_id VARCHAR(36),
    reason LONGTEXT,
    latest_event_id VARCHAR(36) NOT NULL,
    FOREIGN KEY (input_id) REFERENCES branes(id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (target_turn_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs (session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id VARCHAR(36) PRIMARY KEY,
    session_id VARCHAR(36) NOT NULL,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    context_id VARCHAR(255) NOT NULL,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    node_id VARCHAR(36) NOT NULL,
    enrollment_event_id VARCHAR(36) NOT NULL,
    source_event_id VARCHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (input_id) REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins (session_id)
/
CREATE TABLE conversation_input_controls (
    session_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    paused TINYINT NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id VARCHAR(36),
    latest_event_id VARCHAR(36) NOT NULL UNIQUE,
    PRIMARY KEY (history_id,session_id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (reviewed_turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER input_control_history_guard_ins BEFORE INSERT ON conversation_input_controls FOR EACH ROW
BEGIN
DECLARE matching_facts BIGINT;

    IF FALSE AND NEW.history_id<>NEW.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20013,MESSAGE_TEXT='Queue control history is immutable';
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.session_id AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.history_id);
    IF matching_facts<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20014,MESSAGE_TEXT='Queue control history requires its canonical event';
    END IF;
END
/
CREATE TRIGGER input_control_history_guard_upd BEFORE UPDATE ON conversation_input_controls FOR EACH ROW
BEGIN
DECLARE matching_facts BIGINT;

    IF TRUE AND NEW.history_id<>OLD.history_id THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20013,MESSAGE_TEXT='Queue control history is immutable';
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND ((CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (CASE (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.session_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.session_id AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.history_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = NEW.history_id);
    IF matching_facts<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20014,MESSAGE_TEXT='Queue control history requires its canonical event';
    END IF;
END
/
