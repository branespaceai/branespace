-- Terminal proof must also detect an unacknowledged Recall under its parent.
CREATE INDEX events_memory_parent_lineage
    ON events(json_extract(payload_json, '$.parent_operation_id'),
              json_extract(payload_json, '$.capability_name'), event_type, sequence)
    WHERE json_type(payload_json, '$.parent_operation_id') = 'text'
      AND json_type(payload_json, '$.capability_name') = 'text';
