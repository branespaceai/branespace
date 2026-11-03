-- Equality on the full plugin value leaves rowid as the index's native suffix;
-- reverse traversal preserves the existing latest-coordination order.
CREATE INDEX relevance_projection_plugin_latest
ON relevance_host_projection_coordination (
    json_extract(authorization_json, '$.source_plugin_id')
);
