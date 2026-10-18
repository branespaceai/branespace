CREATE TABLE private_conversation_deletions (
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(conversation_id)<=72),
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

-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE NONCLUSTERED(turn_id, conversation_id)
/
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE NONCLUSTERED(conversation_id, deletion_event_id)
/
CREATE TABLE scheduled_conversation_refs (
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(conversation_id)<=72),
    creation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(creation_event_id)<=72),
    live_conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(live_conversation_id)<=72),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(deletion_event_id)<=72),
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
CREATE TABLE scheduled_turn_refs (
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    conversation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(conversation_id)<=72),
    accepted_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(accepted_event_id)<=72),
    live_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(live_turn_id)<=72),
    deletion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(deletion_event_id)<=72),
    UNIQUE NONCLUSTERED(turn_id, conversation_id),
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id),
    FOREIGN KEY(accepted_event_id) REFERENCES events(id),
    FOREIGN KEY(live_turn_id, conversation_id) REFERENCES conversation_agent_turns(turn_id, conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_turn_id IS NOT NULL AND live_turn_id = turn_id AND deletion_event_id IS NULL)
        OR (live_turn_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
ALTER TABLE scheduled_tasks ADD CONSTRAINT scheduled_conversation_fk
    FOREIGN KEY(conversation_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_conversation_fk
    FOREIGN KEY(session_id) REFERENCES scheduled_conversation_refs(conversation_id)
/
ALTER TABLE scheduled_occurrences ADD CONSTRAINT occurrence_turn_parent_fk
    FOREIGN KEY(turn_id, session_id) REFERENCES scheduled_turn_refs(turn_id, conversation_id)
/
