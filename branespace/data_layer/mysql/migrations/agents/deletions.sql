-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE private_conversation_deletions (
    conversation_id VARCHAR(36) PRIMARY KEY,
    principal_id VARCHAR(36) NOT NULL,
    private_space_id VARCHAR(36) NOT NULL,
    conversation_event_id VARCHAR(36) NOT NULL,
    ownership_relation_id VARCHAR(36) NOT NULL,
    ownership_event_id VARCHAR(36) NOT NULL,
    deletion_event_id VARCHAR(36) NOT NULL UNIQUE,
    previous_revision BIGINT NOT NULL CHECK (previous_revision>0),
    command_origin VARCHAR(12) NOT NULL CHECK (command_origin IN ('local.cli','local.http','managed.http')),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (conversation_event_id) REFERENCES events(id),
    FOREIGN KEY (ownership_event_id) REFERENCES events(id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX private_deletion_scope ON private_conversation_deletions (principal_id,
    private_space_id,
    conversation_id)
/
CREATE TABLE conversation_agent_session_content_deletions (
    session_id VARCHAR(36) NOT NULL,
    content_object_id VARCHAR(64) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    deletion_event_id VARCHAR(36) NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (session_id,content_object_id),
    FOREIGN KEY (deletion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX conversation_deletion_created ON conversation_agent_session_content_deletions (created_at,
    session_id,
    content_object_id)
/
