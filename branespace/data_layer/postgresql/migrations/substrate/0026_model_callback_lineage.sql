-- Exact bytewise correlations; no coercion from numeric/boolean JSON values.
CREATE INDEX events_model_move_lineage
    ON events(((payload_json::jsonb->>'move_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'move_id') = 'string';
CREATE INDEX events_model_invocation_lineage
    ON events(((payload_json::jsonb->>'invocation_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'invocation_id') = 'string';
