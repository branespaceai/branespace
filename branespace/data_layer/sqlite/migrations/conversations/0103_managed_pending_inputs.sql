-- Immutable enrolled-origin capture for the managed private queue.
CREATE TABLE managed_pending_input_origins (
    input_id TEXT PRIMARY KEY REFERENCES conversation_pending_inputs(input_id),
    session_id TEXT NOT NULL REFERENCES branes(id),
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    context_id TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES branes(id),
    private_space_id TEXT NOT NULL REFERENCES branes(id),
    node_id TEXT NOT NULL REFERENCES branes(id),
    enrollment_event_id TEXT NOT NULL REFERENCES events(id),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id)
);
CREATE INDEX managed_pending_origins_session ON managed_pending_input_origins(session_id, input_id);
CREATE INDEX pending_input_fact_identity ON events(event_type, json_extract(payload_json, '$.input_id'), sequence);
CREATE INDEX pending_control_fact_identity ON events(event_type, json_extract(payload_json, '$.session_id'), sequence);
