-- Canonical channel facts remain in the shared event ledger.
CREATE INDEX remote_channel_record_events_idx
    ON events(source, ((payload_json::jsonb #>> '{record_id}') COLLATE "C"), sequence)
    WHERE source = 'kernel.remote_channels';
