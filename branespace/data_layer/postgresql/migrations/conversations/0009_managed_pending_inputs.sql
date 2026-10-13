-- Private queued intent retains origin identity, never an execution credential.
CREATE TABLE managed_pending_input_origins (
    input_id TEXT COLLATE "C" PRIMARY KEY REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    session_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    store_id TEXT COLLATE "C" NOT NULL,
    history_id TEXT COLLATE "C" NOT NULL,
    context_id TEXT COLLATE "C" NOT NULL,
    principal_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    private_space_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    node_id TEXT COLLATE "C" NOT NULL REFERENCES enrolled_nodes(node_id),
    enrollment_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);
CREATE INDEX managed_pending_origin_session ON managed_pending_input_origins(session_id);

CREATE TABLE conversation_input_controls (
    session_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    paused BOOLEAN NOT NULL,
    reviewed_turn_id TEXT COLLATE "C" REFERENCES branes(id),
    latest_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);
CREATE INDEX managed_pending_input_events ON events
    (event_type, ((payload_json::jsonb->>'input_id') COLLATE "C"), sequence);
CREATE INDEX managed_pending_control_events ON events
    (event_type, ((payload_json::jsonb->>'session_id') COLLATE "C"), sequence);
