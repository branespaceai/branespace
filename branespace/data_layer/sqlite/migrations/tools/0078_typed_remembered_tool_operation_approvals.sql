-- Add typed conversation consent; preserve all existing approval bytes and identities.
CREATE TABLE agent_tool_operation_approvals_v78 (
    approval_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    source_model_move_id TEXT NOT NULL REFERENCES moves(id),
    state TEXT NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'denied', 'expired', 'invalidated')),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision BETWEEN 1 AND 3),
    record_digest TEXT NOT NULL CHECK (
        length(record_digest) = 71 AND substr(record_digest, 1, 7) = 'sha256:'
        AND substr(record_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    record_json TEXT NOT NULL CHECK (
        length(CAST(record_json AS BLOB)) <= 16384
        AND json_valid(record_json) AND json_type(record_json) = 'object'
        AND json_extract(record_json, '$.schema_id') IN (
            'agent.run.tool_operation_approval.v1',
            'agent.run.tool_delegated_operation_approval.v1',
            'agent.run.tool_remembered_operation_approval.v1',
            'agent.run.remote_tool_operation_approval.v1',
            'agent.run.typed_tool_remembered_operation_approval.v1'
        )
        AND json_type(record_json, '$.schema_version') IS 'integer'
        AND json_extract(record_json, '$.schema_version') IS 1
        AND json_extract(record_json, '$.approval_id') IS approval_id
        AND json_extract(record_json, '$.run_id') IS run_id
        AND json_extract(record_json, '$.source_model_move_id') IS source_model_move_id
        AND json_extract(record_json, '$.state') IS state
        AND json_type(record_json, '$.revision') IS 'integer'
        AND json_extract(record_json, '$.revision') IS revision
    ),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);
INSERT INTO agent_tool_operation_approvals_v78 SELECT * FROM agent_tool_operation_approvals;
DROP TABLE agent_tool_operation_approvals;
ALTER TABLE agent_tool_operation_approvals_v78 RENAME TO agent_tool_operation_approvals;
CREATE UNIQUE INDEX agent_tool_one_pending_approval_per_run
    ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared', 'approved');
