-- The hash bounds index width only; readers retain full C-collated equality.
CREATE INDEX relevance_projection_plugin_latest
ON relevance_host_projection_coordination (
    (md5(authorization_json::jsonb #>> '{source_plugin_id}') COLLATE "C"),
    coordination_sequence DESC
);
