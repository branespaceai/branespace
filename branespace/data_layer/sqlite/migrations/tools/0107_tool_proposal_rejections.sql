-- Source-Move exclusion is independent of projections. Inventory retains the Run index.
CREATE INDEX events_source_model_type_sequence
    ON events(json_extract(payload_json, '$.source_model_move_id'), event_type, sequence);
