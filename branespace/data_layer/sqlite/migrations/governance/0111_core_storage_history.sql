CREATE TABLE core_storage_history_receipts (
    receipt_id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    payload_digest TEXT NOT NULL CHECK (
        length(payload_digest) = 64 AND payload_digest NOT GLOB '*[^0-9a-f]*'
    )
);

CREATE TRIGGER core_history_receipts_no_update
BEFORE UPDATE ON core_storage_history_receipts
BEGIN
    SELECT RAISE(ABORT, 'Core history receipts are append-only');
END;

CREATE TRIGGER core_history_receipts_no_delete
BEFORE DELETE ON core_storage_history_receipts
BEGIN
    SELECT RAISE(ABORT, 'Core history receipts are append-only');
END;

CREATE INDEX core_history_transition_lookup ON events (
    json_extract(payload_json, '$.restore_id'), sequence
) WHERE event_type = 'kernel.storage.history_transitioned.v1';
