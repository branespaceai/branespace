-- Permanent exclusions belong to the new history and survive later backups.
CREATE TABLE core_history_deletion_exclusions (
    history_id TEXT NOT NULL REFERENCES branes(id),
    conversation_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (
        length(payload_digest)=64 AND payload_digest NOT GLOB '*[^0-9a-f]*'
    ),
    PRIMARY KEY (history_id, conversation_id)
);
CREATE TRIGGER core_history_exclusions_no_update
BEFORE UPDATE ON core_history_deletion_exclusions
BEGIN SELECT RAISE(ABORT, 'Core deletion exclusions are append-only'); END;
CREATE TRIGGER core_history_exclusions_no_delete
BEFORE DELETE ON core_history_deletion_exclusions
BEGIN SELECT RAISE(ABORT, 'Core deletion exclusions are append-only'); END;
CREATE INDEX core_history_deletion_exclusions_events ON events (
    json_extract(payload_json, '$.history_id'), sequence
) WHERE event_type='kernel.conversation.deletion_excluded_after_restore.v1';
