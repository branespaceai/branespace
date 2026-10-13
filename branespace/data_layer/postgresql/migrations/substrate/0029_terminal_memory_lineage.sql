-- Terminal proof must also detect an unacknowledged Recall under its parent.
CREATE INDEX events_memory_parent_lineage
    ON events(((payload_json::jsonb->>'parent_operation_id') COLLATE "C"),
              ((payload_json::jsonb->>'capability_name') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'parent_operation_id') = 'string'
      AND jsonb_typeof(payload_json::jsonb->'capability_name') = 'string';
