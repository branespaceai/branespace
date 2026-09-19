CREATE TABLE feedback_assessments (
    assessment_id TEXT PRIMARY KEY REFERENCES branes(id),
    actor_id TEXT NOT NULL,
    context_authority_id TEXT NOT NULL,
    context_brane_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);
CREATE INDEX feedback_assessments_context
    ON feedback_assessments(actor_id, context_authority_id, context_brane_id, kind);
CREATE TABLE feedback_command_receipts (
    command_id TEXT PRIMARY KEY,
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);
