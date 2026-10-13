CREATE TABLE feedback_assessments (
    assessment_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES branes(id),
    actor_id VARCHAR2(512 BYTE) NOT NULL,
    context_authority_id VARCHAR2(512 BYTE) NOT NULL,
    context_brane_id VARCHAR2(512 BYTE) NOT NULL,
    kind VARCHAR2(512 BYTE) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision>0),
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
CREATE INDEX feedback_assessments_context ON feedback_assessments(actor_id,context_authority_id,context_brane_id,kind,assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id VARCHAR2(36 BYTE) PRIMARY KEY,
    event_sequence NUMBER(19) NOT NULL REFERENCES events(sequence),
    payload_json CLOB NOT NULL CHECK (payload_json IS JSON STRICT)
)
/
