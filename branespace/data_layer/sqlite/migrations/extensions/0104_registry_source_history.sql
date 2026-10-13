-- Keep canonical agreement bounded to the selected source's own event family.
-- A malformed family row still participates and is rejected by the reader.
CREATE INDEX events_registry_source_history_idx
ON events (json_extract(payload_json, '$.source_id'), sequence)
WHERE (
    event_type IN (
        'kernel.plugin_registry_source.created',
        'kernel.plugin_registry_source.replaced',
        'kernel.plugin_registry_source.deleted'
    ) OR source = 'kernel.plugin_registry_sources'
);
