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
