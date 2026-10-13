-- Model acknowledgement needs only an exact correlation and a duplicate witness.
CREATE INDEX events_model_move_lineage
    ON events(json_extract(payload_json, '$.move_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.move_id') = 'text';
CREATE INDEX events_model_invocation_lineage
    ON events(json_extract(payload_json, '$.invocation_id'), event_type, sequence)
    WHERE json_type(payload_json, '$.invocation_id') = 'text';
