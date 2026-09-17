-- Rebuildable source metadata, derived exclusively from canonical message and
-- lifecycle events. Embeddings and ranking remain in the relevance provider.
CREATE TABLE conversation_relevance_messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    eligible INTEGER NOT NULL CHECK (eligible IN (0, 1)),
    source_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    changed_event_sequence INTEGER NOT NULL REFERENCES events(sequence)
);
CREATE INDEX conversation_relevance_messages_focus_idx
ON conversation_relevance_messages(conversation_id, eligible, message_id);

CREATE TABLE conversation_relevance_changes (
    corpus_revision INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES conversation_relevance_messages(message_id),
    source_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    UNIQUE(message_id, source_event_sequence)
);
CREATE INDEX conversation_relevance_changes_message_idx
ON conversation_relevance_changes(message_id, corpus_revision DESC);

CREATE TRIGGER conversation_relevance_message_inserted
AFTER INSERT ON conversation_relevance_messages BEGIN
    INSERT INTO conversation_relevance_changes(message_id, source_event_sequence)
    VALUES (NEW.message_id, NEW.changed_event_sequence);
END;
CREATE TRIGGER conversation_relevance_eligibility_changed
AFTER UPDATE OF eligible, changed_event_sequence ON conversation_relevance_messages
WHEN NEW.changed_event_sequence != OLD.changed_event_sequence BEGIN
    INSERT INTO conversation_relevance_changes(message_id, source_event_sequence)
    VALUES (NEW.message_id, NEW.changed_event_sequence);
END;

INSERT INTO conversation_relevance_messages
SELECT
    CASE WHEN e.event_type = 'kernel.conversation.turn.accepted'
        THEN json_extract(e.payload_json, '$.submitted_message_id')
        ELSE json_extract(e.payload_json, '$.output_message_id') END,
    json_extract(e.payload_json, '$.conversation_id'),
    json_extract(e.payload_json, '$.turn_id'),
    CASE WHEN e.event_type = 'kernel.conversation.turn.accepted'
        THEN json_extract(e.payload_json, '$.submitted_content_object_id')
        ELSE json_extract(e.payload_json, '$.output_content_object_id') END,
    CASE WHEN e.event_type = 'kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
    COALESCE((SELECT lifecycle.event_type = 'kernel.conversation.session.restored'
        FROM events AS lifecycle
        WHERE lifecycle.source = 'kernel.conversation.runtime'
          AND lifecycle.event_type IN ('kernel.conversation.session.archived',
              'kernel.conversation.session.restored', 'kernel.conversation.session.deleted')
          AND json_extract(lifecycle.payload_json, '$.session_id') =
              json_extract(e.payload_json, '$.conversation_id')
        ORDER BY lifecycle.sequence DESC LIMIT 1), 1),
    e.sequence,
    MAX(e.sequence, COALESCE((SELECT MAX(lifecycle.sequence) FROM events AS lifecycle
        WHERE lifecycle.source = 'kernel.conversation.runtime'
          AND lifecycle.event_type IN ('kernel.conversation.session.archived',
              'kernel.conversation.session.restored', 'kernel.conversation.session.deleted')
          AND json_extract(lifecycle.payload_json, '$.session_id') =
              json_extract(e.payload_json, '$.conversation_id')), e.sequence))
FROM events AS e
WHERE e.source = 'kernel.conversation.runtime'
  AND e.event_type IN ('kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed')
ORDER BY e.sequence;

CREATE TRIGGER conversation_relevance_message_event
AFTER INSERT ON events
WHEN NEW.source = 'kernel.conversation.runtime' AND NEW.event_type IN (
    'kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed') BEGIN
    INSERT INTO conversation_relevance_messages VALUES (
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted'
            THEN json_extract(NEW.payload_json, '$.submitted_message_id')
            ELSE json_extract(NEW.payload_json, '$.output_message_id') END,
        json_extract(NEW.payload_json, '$.conversation_id'),
        json_extract(NEW.payload_json, '$.turn_id'),
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted'
            THEN json_extract(NEW.payload_json, '$.submitted_content_object_id')
            ELSE json_extract(NEW.payload_json, '$.output_content_object_id') END,
        CASE WHEN NEW.event_type = 'kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
        COALESCE((SELECT archived = 0 FROM conversation_agent_sessions
            WHERE conversation_id = json_extract(NEW.payload_json, '$.conversation_id')), 1),
        NEW.sequence, NEW.sequence
    );
END;

CREATE TRIGGER conversation_relevance_lifecycle_event
AFTER INSERT ON events
WHEN NEW.source = 'kernel.conversation.runtime' AND NEW.event_type IN (
    'kernel.conversation.session.archived', 'kernel.conversation.session.restored',
    'kernel.conversation.session.deleted') BEGIN
    UPDATE conversation_relevance_messages
    SET eligible = (NEW.event_type = 'kernel.conversation.session.restored'),
        changed_event_sequence = NEW.sequence
    WHERE conversation_id = json_extract(NEW.payload_json, '$.session_id');
END;
