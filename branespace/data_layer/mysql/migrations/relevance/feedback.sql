-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE feedback_assessments (
    assessment_id VARCHAR(36) PRIMARY KEY,
    actor_id VARCHAR(512) NOT NULL,
    context_authority_id VARCHAR(512) NOT NULL,
    context_brane_id VARCHAR(512) NOT NULL,
    kind VARCHAR(512) NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (assessment_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX feedback_assessments_context ON feedback_assessments (actor_id(64),
    context_authority_id(64),
    context_brane_id(64),
    kind(64),
    assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id VARCHAR(36) PRIMARY KEY,
    event_sequence BIGINT NOT NULL,
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
