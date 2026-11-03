-- Exact OAuth refresh-maintenance permission event coordinates.
-- Current and historical-prefix reads validate the canonical event body independently.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_refresh_scope_digest VARCHAR2(71 CHAR) GENERATED ALWAYS AS (CASE WHEN source=''kernel.permissions'' AND event_type IN (''kernel.permission.scoped_granted'',''kernel.permission.scoped_revoked'') AND JSON_VALUE(payload_json, ''$.caller_plugin_id.stringOnly()'' RETURNING VARCHAR2(256) NULL ON ERROR)=''ai.branespace.core.connections'' AND JSON_VALUE(payload_json, ''$.capability_name.stringOnly()'' RETURNING VARCHAR2(256) NULL ON ERROR)=''connection.authorization.oauth.token.refresh'' AND JSON_VALUE(payload_json, ''$.risk_class.stringOnly()'' RETURNING VARCHAR2(256) NULL ON ERROR)=''critical'' AND JSON_VALUE(payload_json, ''$.authority_scope_schema_id.stringOnly()'' RETURNING VARCHAR2(256) NULL ON ERROR)=''connection.authorization.oauth.refresh_maintenance.scope.v1'' THEN JSON_VALUE(payload_json, ''$.authority_scope_digest.stringOnly()'' RETURNING VARCHAR2(71) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_refresh_scope_current_idx ON events (oauth_refresh_scope_digest,sequence)
/
