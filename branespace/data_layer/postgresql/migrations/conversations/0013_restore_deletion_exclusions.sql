-- Permanent exclusions are new-history facts, never fabricated deletion events.
CREATE TABLE core_history_deletion_exclusions (
    history_id TEXT COLLATE "C" NOT NULL REFERENCES branes(id),
    conversation_id TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (history_id, conversation_id)
);
CREATE TRIGGER core_history_deletion_exclusions_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON core_history_deletion_exclusions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();
CREATE INDEX core_history_deletion_exclusions_events ON events
    ((payload_json::jsonb->>'history_id') COLLATE "C", sequence)
    WHERE event_type = 'kernel.conversation.deletion_excluded_after_restore.v1';
