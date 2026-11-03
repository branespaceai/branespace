-- Private exact source lookup. Full coordinate predicates remain mandatory.
-- Reuse the admitted full-CLOB framing/hash implementation with fixed domain tags.
CREATE FUNCTION projection_source_coordinate (
    p_authority CLOB, p_corpus CLOB, p_plugin CLOB
) RETURN RAW AUTHID DEFINER DETERMINISTIC IS
BEGIN
    -- Existing CLOB comparisons never match an absent/non-string selector.
    IF p_authority IS NULL OR p_corpus IS NULL OR p_plugin IS NULL THEN RETURN NULL; END IF;
    RETURN scoped_fact_coordinate(p_authority,p_corpus,p_plugin,
        TO_CLOB('relevance.projection.source'),TO_CLOB('v1'));
END;
/
-- Adding the virtual field invalidates the fixed projection trigger row shapes.
BEGIN
    EXECUTE IMMEDIATE q'[ALTER TABLE relevance_host_projection_coordination ADD (
    source_coordinate_key RAW(32) GENERATED ALWAYS AS (
        CAST(projection_source_coordinate(source_authority_id,source_corpus_id,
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
CREATE INDEX relevance_projection_source_idx ON relevance_host_projection_coordination
    (source_coordinate_key,lifecycle_state,job_id)
/
