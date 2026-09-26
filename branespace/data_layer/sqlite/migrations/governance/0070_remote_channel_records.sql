-- ADR-170 records remain canonical events. This index is rebuildable and owns
-- no mutable route, message or delivery truth.
CREATE INDEX remote_channel_record_events_idx
    ON events(source, json_extract(payload_json, '$.record_id'), sequence)
    WHERE source = 'kernel.remote_channels';
