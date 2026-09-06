-- Invocation metadata lives in canonical events and its existing brane/relation
-- projections. These indexes bound replay and prevent duplicate reservations.
CREATE INDEX agent_tool_invocation_event_lineage
    ON events(json_extract(payload_json, '$.invocation_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.invocation.reserved',
        'kernel.agent_tool.invocation.dispatch_started',
        'kernel.agent_tool.invocation.settled'
    );

CREATE UNIQUE INDEX agent_tool_invocation_call_reservation
    ON events(json_extract(payload_json, '$.run_id'), json_extract(payload_json, '$.call_ordinal'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE UNIQUE INDEX agent_tool_invocation_identity_reservation
    ON events(json_extract(payload_json, '$.invocation_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE UNIQUE INDEX agent_tool_invocation_approval_consumption
    ON events(json_extract(payload_json, '$.record.approved_record.approval_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';
