-- Plugin-wide inspection keeps exact full-string validation after indexed selection.
ALTER TABLE relevance_host_projection_coordination ADD COLUMN source_plugin_key BINARY(32)
GENERATED ALWAYS AS (
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(authorization_json,'$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING'
    THEN UNHEX(SHA2(CONVERT(JSON_UNQUOTE(JSON_EXTRACT(authorization_json,'$.source_plugin_id')) USING utf8mb4),256)) END
) VIRTUAL INVISIBLE
/
CREATE INDEX relevance_projection_plugin_latest ON relevance_host_projection_coordination
    (source_plugin_key,coordination_sequence DESC)
/
