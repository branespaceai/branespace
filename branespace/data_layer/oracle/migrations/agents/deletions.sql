-- Content-free ownership/deletion receipts survive removal of their graph.
CREATE TABLE private_conversation_deletions (
    conversation_id VARCHAR2(36 BYTE) PRIMARY KEY,
    principal_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    private_space_id VARCHAR2(36 BYTE) NOT NULL REFERENCES branes(id),
    conversation_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    ownership_relation_id VARCHAR2(36 BYTE) NOT NULL,
    ownership_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    deletion_event_id VARCHAR2(36 BYTE) NOT NULL UNIQUE REFERENCES events(id),
    previous_revision NUMBER(19) NOT NULL CHECK (previous_revision>0),
    command_origin VARCHAR2(12 BYTE) NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http'))
)
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions(principal_id,private_space_id,conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id VARCHAR2(36 BYTE) NOT NULL,
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    created_at VARCHAR2(64 BYTE) NOT NULL,
    PRIMARY KEY (session_id,content_object_id)
)
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions(created_at,session_id,content_object_id)
/

-- Scheduling retains only content-free deleted target references.
ALTER TABLE conversation_agent_turns ADD CONSTRAINT schedule_turn_parent_key UNIQUE(turn_id, conversation_id)
/
ALTER TABLE private_conversation_deletions ADD CONSTRAINT schedule_deletion_parent_key UNIQUE(conversation_id, deletion_event_id)
/
CREATE TABLE scheduled_conversation_refs (
    conversation_id VARCHAR2(36 BYTE) PRIMARY KEY,
    creation_event_id VARCHAR2(36 BYTE) NOT NULL,
    live_conversation_id VARCHAR2(36 BYTE),
    deletion_event_id VARCHAR2(36 BYTE),
    FOREIGN KEY(creation_event_id) REFERENCES events(id),
    FOREIGN KEY(live_conversation_id) REFERENCES conversation_agent_sessions(conversation_id),
    FOREIGN KEY(conversation_id, deletion_event_id)
        REFERENCES private_conversation_deletions(conversation_id, deletion_event_id),
    CHECK ((live_conversation_id IS NOT NULL AND live_conversation_id = conversation_id AND deletion_event_id IS NULL)
        OR (live_conversation_id IS NULL AND deletion_event_id IS NOT NULL))
)
/
CREATE TABLE scheduled_turn_refs (
    turn_id VARCHAR2(36 BYTE) PRIMARY KEY,
    conversation_id VARCHAR2(36 BYTE) NOT NULL,
    accepted_event_id VARCHAR2(36 BYTE) NOT NULL,
    live_turn_id VARCHAR2(36 BYTE),
    deletion_event_id VARCHAR2(36 BYTE),
    UNIQUE(turn_id, conversation_id),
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
