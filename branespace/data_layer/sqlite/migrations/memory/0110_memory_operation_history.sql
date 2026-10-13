-- Receipt reads retain every intent/outcome with this exact operation identity.
CREATE INDEX events_memory_operation_lineage
    ON events(json_extract(payload_json, '$.operation_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.operation_id') = 'text';
