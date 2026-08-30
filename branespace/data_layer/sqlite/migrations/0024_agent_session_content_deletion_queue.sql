CREATE TABLE conversation_agent_session_content_deletions (
    session_id TEXT NOT NULL CHECK (
        typeof(session_id) = 'text' AND length(session_id) = 36
    ),
    content_object_id TEXT NOT NULL CHECK (
        typeof(content_object_id) = 'text'
        AND length(content_object_id) = 64
        AND content_object_id NOT GLOB '*[^0123456789abcdef]*'
    ),
    deletion_event_id TEXT NOT NULL REFERENCES events(id) CHECK (
        typeof(deletion_event_id) = 'text' AND length(deletion_event_id) = 36
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    PRIMARY KEY (session_id, content_object_id)
);

CREATE INDEX conversation_agent_session_content_deletions_created_idx
ON conversation_agent_session_content_deletions (created_at, session_id, content_object_id);
