-- Canonical events remain authority; this append-only receipt index is derived.
CREATE TABLE core_storage_history_receipts (
    receipt_id TEXT COLLATE "C" PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$')
);
CREATE TRIGGER core_history_receipts_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
    ON core_storage_history_receipts FOR EACH STATEMENT EXECUTE FUNCTION reject_core_event_mutation();
CREATE INDEX core_history_transition_lookup ON events
    ((payload_json::jsonb->>'restore_id') COLLATE "C", sequence)
    WHERE event_type = 'kernel.storage.history_transitioned.v1';
