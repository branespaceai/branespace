-- Exact Run identity independent of the deployment's default collation.
CREATE INDEX events_runtime_run_lineage
    ON events(((payload_json::jsonb->>'run_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'run_id') = 'string';
