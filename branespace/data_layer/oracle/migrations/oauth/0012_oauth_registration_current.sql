-- Bounded canonical OAuth lookups and an atomic, rebuildable selection pointer.
-- EVENTS column changes invalidate two cross-table guards as well as its own
-- triggers. Recompile those exact dependencies within each started DDL receipt.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_slot_digest VARCHAR2(71 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.connection_authorization.oauth.client_registration.published'', ''kernel.connection_authorization.oauth.client_registration.retired'', ''kernel.connection_authorization.oauth.client_registration_selection.published'', ''kernel.connection_authorization.oauth.client_registration_selection.cleared'') THEN JSON_VALUE(payload_json, ''$.slot_digest.stringOnly()'' RETURNING VARCHAR2(71) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_slot_head_idx ON events (oauth_slot_digest, sequence DESC)
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_selection_id VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.connection_authorization.oauth.client_registration_selection.published'') THEN JSON_VALUE(payload_json, ''$.selection_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_selection_lookup_idx ON events (oauth_selection_id, sequence DESC)
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (remote_source_id VARCHAR2(36 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.agent_tool.remote_source.created'', ''kernel.agent_tool.remote_source.updated'', ''kernel.agent_tool.remote_source.disabled'', ''kernel.agent_tool.remote_source.deleted'') THEN JSON_VALUE(payload_json, ''$.source_brane_id.stringOnly()'' RETURNING VARCHAR2(36) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_source_head_idx ON events (remote_source_id, sequence DESC)
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (oauth_connection_id VARCHAR2(512 CHAR) GENERATED ALWAYS AS (CASE WHEN event_type IN (''kernel.connection.created'', ''kernel.connection.updated'', ''kernel.connection.disabled'', ''kernel.connection.deleted'') THEN JSON_VALUE(payload_json, ''$.connection_id.stringOnly()'' RETURNING VARCHAR2(512) NULL ON ERROR) END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX oauth_connection_head_idx ON events (oauth_connection_id, sequence DESC)
/
CREATE TABLE external_authorization_registration_selection_slots (
    slot_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    revision NUMBER(19) NOT NULL CHECK (revision >= 1),
    selection_id VARCHAR2(36 BYTE),
    record_digest VARCHAR2(71 BYTE),
    last_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    CHECK ((selection_id IS NULL AND record_digest IS NULL)
        OR (selection_id IS NOT NULL AND record_digest IS NOT NULL))
)
/
INSERT INTO external_authorization_registration_selection_slots
    (slot_digest, revision, selection_id, record_digest, last_event_id)
SELECT oauth_slot_digest, JSON_VALUE(payload_json, '$.expected_slot_revision' RETURNING NUMBER) + 1,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN oauth_selection_id END,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN JSON_VALUE(payload_json, '$.record_digest' RETURNING VARCHAR2(71)) END,
    id
FROM (
    SELECT events.*, ROW_NUMBER() OVER (
        PARTITION BY oauth_slot_digest ORDER BY sequence DESC
    ) AS slot_position
    FROM events
    WHERE event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared')
        AND oauth_slot_digest IS NOT NULL
) latest WHERE slot_position=1
/
CREATE TRIGGER ORACLE_CHANGED_D53B0169B8B5 BEFORE INSERT OR UPDATE OR DELETE ON EXTERNAL_AUTHORIZATION_REGISTRATION_SELECTION_SLOTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
