-- Private plugin-only inspection selector. Full CLOB comparisons remain mandatory.
-- The existing source hash frames a distinct fixed domain and the complete plugin value.
BEGIN
    EXECUTE IMMEDIATE q'[ALTER TABLE relevance_host_projection_coordination ADD (
    source_plugin_key RAW(32) GENERATED ALWAYS AS (
        CAST(projection_source_coordinate(TO_CLOB('relevance.projection.plugin'),TO_CLOB('v1'),
            JSON_VALUE(authorization_json,'$.source_plugin_id.stringOnly()' RETURNING CLOB)) AS RAW(32))
    ) VIRTUAL
)]';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_shape COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER jobs_relevance_projection_identity_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER jobs_relevance_projection_terminal_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER jobs_relevance_projection_terminal_insert_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_acquisition_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_checkpoint_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_identity_immutable COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_insert_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_insert_job_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_lifecycle_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_lifecycle_only_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_no_delete COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_operation_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_target_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_immutable COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_no_delete COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_source_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_327902426A05 COMPILE';
END;
/
CREATE INDEX relevance_projection_plugin_idx ON relevance_host_projection_coordination
    (source_plugin_key,coordination_sequence DESC)
/
