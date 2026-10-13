-- Rebuildable Core source metadata and contextual assessments. No provider index.
CREATE TABLE conversation_relevance_messages (
    message_id TEXT COLLATE "C" PRIMARY KEY,
    conversation_id TEXT COLLATE "C" NOT NULL,
    turn_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    role TEXT COLLATE "C" NOT NULL CHECK (role IN ('user', 'assistant')),
    eligible BOOLEAN NOT NULL,
    source_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    changed_event_sequence BIGINT NOT NULL REFERENCES events(sequence)
);
CREATE INDEX conversation_relevance_messages_focus_idx
    ON conversation_relevance_messages(conversation_id, eligible, message_id);

CREATE TABLE conversation_relevance_changes (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision > 0),
    message_id TEXT COLLATE "C" NOT NULL REFERENCES conversation_relevance_messages(message_id),
    source_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    UNIQUE(message_id, source_event_sequence)
);
CREATE INDEX conversation_relevance_changes_message_idx
    ON conversation_relevance_changes(message_id, corpus_revision DESC);

CREATE FUNCTION record_message_relevance_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Rollback must not leave a gap in the feed. Core's writer owns allocation;
    -- a PostgreSQL sequence would consume values even when its transaction aborts.
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF NOT FOUND THEN RAISE EXCEPTION 'message source writer is unavailable'; END IF;
    INSERT INTO conversation_relevance_changes(corpus_revision, message_id, source_event_sequence)
    SELECT COALESCE(MAX(corpus_revision),0)+1, NEW.message_id, NEW.changed_event_sequence
    FROM conversation_relevance_changes;
    RETURN NEW;
END;
$$;
CREATE TRIGGER conversation_relevance_message_inserted
    AFTER INSERT ON conversation_relevance_messages
    FOR EACH ROW EXECUTE FUNCTION record_message_relevance_change();
CREATE TRIGGER conversation_relevance_eligibility_changed
    AFTER UPDATE OF eligible, changed_event_sequence ON conversation_relevance_messages
    FOR EACH ROW WHEN (NEW.changed_event_sequence != OLD.changed_event_sequence)
    EXECUTE FUNCTION record_message_relevance_change();

-- Existing immutable events can reconstruct the current source projection.
-- This creates no message content or lifecycle facts.
INSERT INTO conversation_relevance_messages
SELECT
    CASE WHEN e.event_type='kernel.conversation.turn.accepted'
        THEN e.payload_json::jsonb->>'submitted_message_id'
        ELSE e.payload_json::jsonb->>'output_message_id' END,
    e.payload_json::jsonb->>'conversation_id', e.payload_json::jsonb->>'turn_id',
    CASE WHEN e.event_type='kernel.conversation.turn.accepted'
        THEN e.payload_json::jsonb->>'submitted_content_object_id'
        ELSE e.payload_json::jsonb->>'output_content_object_id' END,
    CASE WHEN e.event_type='kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
    COALESCE(lifecycle.event_type='kernel.conversation.session.restored', TRUE),
    e.sequence, GREATEST(e.sequence, COALESCE(lifecycle.sequence, e.sequence))
FROM events e
LEFT JOIN LATERAL (
    SELECT event_type, sequence FROM events l
    WHERE l.source='kernel.conversation.runtime' AND l.event_type IN (
        'kernel.conversation.session.archived', 'kernel.conversation.session.restored',
        'kernel.conversation.session.deleted')
      AND l.payload_json::jsonb->>'session_id'=e.payload_json::jsonb->>'conversation_id'
    ORDER BY sequence DESC LIMIT 1
) lifecycle ON TRUE
WHERE e.source='kernel.conversation.runtime'
  AND e.event_type IN ('kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed')
ORDER BY e.sequence;

CREATE FUNCTION project_message_relevance_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE payload JSONB; target_message TEXT;
BEGIN
    payload := NEW.payload_json::jsonb;
    IF NEW.event_type IN ('kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed') THEN
        INSERT INTO conversation_relevance_messages VALUES (
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted'
                THEN payload->>'submitted_message_id' ELSE payload->>'output_message_id' END,
            payload->>'conversation_id', payload->>'turn_id',
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted'
                THEN payload->>'submitted_content_object_id' ELSE payload->>'output_content_object_id' END,
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
            COALESCE((SELECT NOT archived FROM conversation_agent_sessions
                WHERE conversation_id=payload->>'conversation_id'), TRUE),
            NEW.sequence, NEW.sequence
        );
    ELSE
        -- Stable key order makes same-event lifecycle changes deterministic.
        FOR target_message IN SELECT message_id FROM conversation_relevance_messages
            WHERE conversation_id=payload->>'session_id' ORDER BY message_id
        LOOP
            UPDATE conversation_relevance_messages
            SET eligible=(NEW.event_type='kernel.conversation.session.restored'),
                changed_event_sequence=NEW.sequence
            WHERE message_id=target_message;
        END LOOP;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER conversation_relevance_event
    AFTER INSERT ON events FOR EACH ROW
    WHEN (NEW.source='kernel.conversation.runtime' AND NEW.event_type IN (
        'kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed',
        'kernel.conversation.session.archived', 'kernel.conversation.session.restored',
        'kernel.conversation.session.deleted'))
    EXECUTE FUNCTION project_message_relevance_event();

CREATE TABLE feedback_assessments (
    assessment_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    actor_id TEXT COLLATE "C" NOT NULL,
    context_authority_id TEXT COLLATE "C" NOT NULL,
    context_brane_id TEXT COLLATE "C" NOT NULL,
    kind TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT COLLATE "C" NOT NULL CHECK (jsonb_typeof(payload_json::jsonb)='object')
);
CREATE INDEX feedback_assessments_context
    ON feedback_assessments(actor_id, context_authority_id, context_brane_id, kind, assessment_id);
CREATE TABLE feedback_command_receipts (
    command_id TEXT COLLATE "C" PRIMARY KEY,
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT COLLATE "C" NOT NULL CHECK (jsonb_typeof(payload_json::jsonb)='object')
);
