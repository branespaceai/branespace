-- 3NF projections: one row per input, one control row per conversation.
-- Command content is retained in the selected database; events are canonical.
CREATE TABLE conversation_pending_inputs (
    input_id TEXT PRIMARY KEY REFERENCES branes(id),
    session_id TEXT NOT NULL REFERENCES branes(id),
    mode TEXT NOT NULL CHECK (mode IN ('queue', 'steer')),
    revision INTEGER NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN
        ('pending', 'dispatching', 'running', 'applied', 'held', 'completed', 'removed')),
    position INTEGER NOT NULL,
    command_object_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    target_turn_id TEXT REFERENCES branes(id),
    turn_id TEXT REFERENCES branes(id),
    reason TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    FOREIGN KEY(input_id,command_object_id)
        REFERENCES structured_content_references(brane_id,object_id)
);
CREATE INDEX pending_inputs_by_session ON conversation_pending_inputs(session_id, position);
CREATE INDEX pending_inputs_by_turn ON conversation_pending_inputs(target_turn_id, state);
-- Every model boundary resolves its exact conversation turn without scanning history.
CREATE INDEX conversation_turns_by_run ON conversation_agent_turns(run_id)
WHERE run_id IS NOT NULL;
CREATE TABLE conversation_input_controls (
    session_id TEXT PRIMARY KEY REFERENCES branes(id),
    revision INTEGER NOT NULL,
    paused INTEGER NOT NULL CHECK (paused IN (0, 1)),
    reviewed_turn_id TEXT REFERENCES branes(id),
    latest_event_id TEXT NOT NULL REFERENCES events(id)
);
CREATE INDEX conversation_input_events ON events(sequence)
WHERE source = 'kernel.conversation_inputs';
