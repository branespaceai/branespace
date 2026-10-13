-- Native tool projections; kernel replay supplies authority from canonical events.
CREATE TABLE agent_tool_operation_approvals (
    approval_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    run_id VARCHAR2(36 BYTE) NOT NULL REFERENCES runs(id),
    source_model_move_id VARCHAR2(36 BYTE) NOT NULL REFERENCES moves(id),
    state VARCHAR2(11 BYTE) NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision NUMBER(1) NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest VARCHAR2(71 BYTE) NOT NULL,
    record_json CLOB NOT NULL CHECK (record_json IS JSON STRICT),
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals (
    CASE WHEN state IN ('prepared','approved') THEN run_id END
)
/
CREATE TRIGGER tool_approval_projection BEFORE INSERT OR UPDATE ON agent_tool_operation_approvals
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual
    WHERE JSON_EXISTS(:NEW.record_json,
        '$?(@.type() == "object" && @.schema_version.type() == "number" && @.schema_version == 1
            && @.schema_id in ("agent.run.tool_operation_approval.v1", "agent.run.tool_delegated_operation_approval.v1",
                "agent.run.tool_remembered_operation_approval.v1", "agent.run.remote_tool_operation_approval.v1",
                "agent.run.typed_tool_remembered_operation_approval.v1")
            && @.approval_id.type() == "string" && @.approval_id == $approval
            && @.run_id.type() == "string" && @.run_id == $run
            && @.source_model_move_id.type() == "string" && @.source_model_move_id == $move
            && @.state.type() == "string" && @.state == $state
            && @.revision.type() == "number" && @.revision == $revision)'
        PASSING :NEW.approval_id AS "approval", :NEW.run_id AS "run",
            :NEW.source_model_move_id AS "move", :NEW.state AS "state", :NEW.revision AS "revision");
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20015,'Tool approval projection is inconsistent'); END IF;
END;
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    state VARCHAR2(8 BYTE) NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json CLOB NOT NULL CHECK (content_json IS JSON STRICT),
    content_digest VARCHAR2(71 BYTE) NOT NULL,
    connection_id VARCHAR2(37 BYTE) NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    source_binding_digest VARCHAR2(71 BYTE) NOT NULL,
    source_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE UNIQUE INDEX tool_invocation_reservation ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.run_id.stringOnly()' RETURNING VARCHAR2(36)) END,
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.call_ordinal.numberOnly()' RETURNING NUMBER) END
)
/
CREATE UNIQUE INDEX tool_invocation_identity ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.invocation_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
CREATE UNIQUE INDEX tool_approval_consumption ON events (
    CASE WHEN source='kernel.agent_tools' AND event_type='kernel.agent_tool.invocation.reserved'
        THEN JSON_VALUE(payload_json, '$.record.approved_record.approval_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
