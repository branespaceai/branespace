-- Index only canonical event coordinates; the event remains authoritative.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE events ADD (storage_effective_admission NUMBER(1) GENERATED ALWAYS AS (CASE WHEN event_type=''kernel.storage.provider_admitted.v1'' OR (event_type=''kernel.storage.history_transitioned.v1'' AND JSON_EXISTS(payload_json, ''$.recovery'')) THEN 1 ELSE 0 END) VIRTUAL)';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
END;
/
CREATE INDEX core_effective_admission_idx ON events (storage_effective_admission,sequence)
/
CREATE INDEX core_preparation_type_idx ON events (event_type,sequence)
/
