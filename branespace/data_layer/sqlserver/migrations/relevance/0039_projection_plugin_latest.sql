-- Plugin-only inspection keeps full string/type checks after indexed selection.
-- Fixed all-source tags and a separate domain distinguish this private selector.
ALTER TABLE relevance_host_projection_coordination ADD source_plugin_key AS (
    [__core__].core_scoped_grant_coordinate(N'all',N'all',
        [__core__].core_json_scalar(authorization_json,N'$',N'source_plugin_id',N'1'),
        N'relevance.projection.plugin',N'v1')
) PERSISTED
/
CREATE INDEX relevance_projection_plugin_latest_idx ON relevance_host_projection_coordination
    (source_plugin_key,coordination_sequence DESC)
/
