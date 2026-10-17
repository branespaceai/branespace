-- Exact operation identity remains independent of deployment collation.
CREATE INDEX events_memory_operation_lineage
    ON events(((payload_json::jsonb->>'operation_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'operation_id') = 'string';
