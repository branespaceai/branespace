CREATE TABLE private_conversation_deletions (
    conversation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    previous_revision BIGINT NOT NULL CHECK (previous_revision>0),
    command_origin nvarchar(12) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http')),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_event_id) REFERENCES events(id),
    FOREIGN KEY (ownership_event_id) REFERENCES events(id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(conversation_event_id)<=72),
    CHECK (DATALENGTH(ownership_event_id)<=72),
    CHECK (DATALENGTH(deletion_event_id)<=72)
)
/
CREATE UNIQUE INDEX private_conversation_deletions_u1 ON private_conversation_deletions(deletion_event_id)
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions (principal_id,
    private_space_id,
    conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (session_id,content_object_id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(deletion_event_id)<=72)
)
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions (created_at,
    session_id,
    content_object_id)
/
