CREATE TABLE conversation_relevance_messages (
    message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(message_id)<=72),
    conversation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    role nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (role IN ('user','assistant')),
    eligible TINYINT NOT NULL CHECK (eligible IN (0,1)),
    source_event_sequence BIGINT NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (changed_event_sequence) REFERENCES events(sequence)
)
/
CREATE INDEX conversation_relevance_messages_focus_idx ON conversation_relevance_messages (conversation_id,
    eligible,
    message_id)
/
CREATE TABLE conversation_relevance_changes (
    corpus_revision BIGINT PRIMARY KEY NONCLUSTERED CHECK (corpus_revision>0),
    message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(message_id)<=72),
    source_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES conversation_relevance_messages(message_id),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX conversation_relevance_changes_u1 ON conversation_relevance_changes(message_id,source_event_sequence)
/
CREATE INDEX conversation_relevance_changes_message_idx ON conversation_relevance_changes (message_id,
    corpus_revision DESC)
/
