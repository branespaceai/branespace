-- Origin-local uncertain work and private managed queue projections.
CREATE TABLE origin_attempt_custody (
    custody_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    context_id VARCHAR2(36 BYTE) NOT NULL REFERENCES local_managed_contexts(context_id),
    local_principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    node_id VARCHAR2(36 BYTE) NOT NULL,
    operation_id VARCHAR2(36 BYTE) NOT NULL,
    attempt_id VARCHAR2(36 BYTE) NOT NULL,
    custody_state VARCHAR2(10 BYTE) NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT),
    prepared_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    UNIQUE (store_id,history_id,node_id,operation_id,attempt_id)
)
/
CREATE TABLE conversation_pending_inputs (
    input_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    "MODE" VARCHAR2(5 BYTE) NOT NULL CHECK ("MODE" IN ('queue','steer')),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position NUMBER(19) NOT NULL CHECK (position>0),
    command_object_id VARCHAR2(64 BYTE) NOT NULL,
    request_digest VARCHAR2(64 BYTE) NOT NULL,
    target_turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    reason CLOB,
    latest_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id)
)
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs(session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    context_id VARCHAR2(255 CHAR) NOT NULL,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    node_id VARCHAR2(36 BYTE) NOT NULL REFERENCES enrolled_nodes(node_id),
    enrollment_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins(session_id)
/
CREATE TABLE conversation_input_controls (
    session_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    history_id VARCHAR2(36 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    paused NUMBER(1) NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id VARCHAR2(36 BYTE) REFERENCES branes(id),
    latest_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    PRIMARY KEY (history_id,session_id)
)
/
CREATE TRIGGER input_control_history_guard BEFORE INSERT OR UPDATE ON conversation_input_controls
FOR EACH ROW
DECLARE
    matching_facts NUMBER;
BEGIN
    IF UPDATING AND :NEW.history_id<>:OLD.history_id THEN
        RAISE_APPLICATION_ERROR(-20013,'Queue control history is immutable');
    END IF;
    SELECT COUNT(*) INTO matching_facts FROM events e WHERE e.id=:NEW.latest_event_id
        AND e.event_type='kernel.conversation_inputs.control.updated'
        AND e.source='kernel.conversation_inputs'
        AND JSON_EXISTS(e.payload_json,
            '$?(@.session_id.type() == "string" && @.history_id.type() == "string" && @.session_id == $session_id && @.history_id == $history_id)'
            PASSING :NEW.session_id AS "session_id", :NEW.history_id AS "history_id");
    IF matching_facts<>1 THEN
        RAISE_APPLICATION_ERROR(-20014,'Queue control history requires its canonical event');
    END IF;
END;
/
