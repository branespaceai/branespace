-- Per-operation tool consent and append-only invocation lineages.
-- Derived consent, OAuth resource fencing and worker composition remain gated.
CREATE TABLE agent_tool_operation_approvals (
    approval_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id),
    source_model_move_id TEXT COLLATE "C" NOT NULL REFERENCES moves(id),
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'denied', 'expired', 'invalidated')),
    revision INTEGER NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest TEXT COLLATE "C" NOT NULL CHECK (record_digest ~ '^sha256:[0-9a-f]{64}$'),
    record_json TEXT NOT NULL CHECK (
        octet_length(record_json) <= 16384
        AND jsonb_typeof(record_json::jsonb) = 'object'
        AND (record_json::jsonb ->> 'schema_id' IN (
            'agent.run.tool_operation_approval.v1',
            'agent.run.tool_delegated_operation_approval.v1',
            'agent.run.tool_remembered_operation_approval.v1',
            'agent.run.remote_tool_operation_approval.v1',
            'agent.run.typed_tool_remembered_operation_approval.v1'
        )
        AND record_json::jsonb -> 'schema_version' = '1'::jsonb
        AND record_json::jsonb ->> 'approval_id' = approval_id
        AND record_json::jsonb ->> 'run_id' = run_id
        AND record_json::jsonb ->> 'source_model_move_id' = source_model_move_id
        AND record_json::jsonb ->> 'state' = state
        AND record_json::jsonb -> 'revision' = to_jsonb(revision)) IS TRUE
    ),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);
CREATE UNIQUE INDEX agent_tool_one_pending_approval_per_run
    ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared', 'approved');
CREATE INDEX agent_tool_approval_event_lineage
    ON events((payload_json::jsonb ->> 'approval_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.operation_approval.transitioned';
-- Both approval and invocation inventories must inspect foreign-source facts too.
CREATE INDEX events_run_type_sequence
    ON events((payload_json::jsonb ->> 'run_id'), event_type, sequence);
CREATE INDEX agent_tool_invocation_event_lineage
    ON events((payload_json::jsonb ->> 'invocation_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.invocation.reserved',
        'kernel.agent_tool.invocation.dispatch_started',
        'kernel.agent_tool.invocation.settled'
    );
CREATE UNIQUE INDEX agent_tool_invocation_call_reservation
    ON events((payload_json::jsonb ->> 'run_id'), (payload_json::jsonb ->> 'call_ordinal'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';
CREATE UNIQUE INDEX agent_tool_invocation_identity_reservation
    ON events((payload_json::jsonb ->> 'invocation_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';
CREATE UNIQUE INDEX agent_tool_invocation_approval_consumption
    ON events((payload_json::jsonb #>> '{record,approved_record,approval_id}'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';
