CREATE TABLE feedback_assessments (
    assessment_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_authority_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    kind nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (assessment_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(assessment_id)<=72)
)
/
CREATE INDEX feedback_assessments_context ON feedback_assessments(actor_id) INCLUDE(context_authority_id,context_brane_id,kind,assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
