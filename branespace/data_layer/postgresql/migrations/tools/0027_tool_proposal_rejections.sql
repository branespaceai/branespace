-- Exact source-Move checks include foreign-source facts as contradiction evidence.
CREATE INDEX events_source_model_type_sequence
    ON events(((payload_json::jsonb ->> 'source_model_move_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb -> 'source_model_move_id') = 'string';
