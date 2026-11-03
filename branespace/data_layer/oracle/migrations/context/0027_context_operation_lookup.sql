-- Eight full binding fields; the generated coordinate never replaces full comparisons.
CREATE FUNCTION context_operation_coordinate (
    p_conversation CLOB, p_provider CLOB, p_connection CLOB, p_model CLOB, p_revision CLOB, p_compactor CLOB, p_compaction_revision CLOB, p_profile CLOB
) RETURN RAW AUTHID DEFINER DETERMINISTIC IS
BEGIN
    IF p_conversation IS NULL OR p_provider IS NULL OR p_model IS NULL OR p_revision IS NULL OR p_compactor IS NULL OR p_profile IS NULL THEN RETURN NULL; END IF;
    RETURN UTL_RAW.CONCAT(
        scoped_fact_coordinate(p_conversation,p_provider,CASE WHEN p_connection IS NULL THEN TO_CLOB('N') ELSE TO_CLOB('S')||p_connection END,p_model,p_revision),
        scoped_fact_coordinate(p_compactor,CASE WHEN p_compaction_revision IS NULL THEN TO_CLOB('N') ELSE TO_CLOB('S')||p_compaction_revision END,p_profile,TO_CLOB('context.operation'),TO_CLOB('v1'))
    );
END;
/
BEGIN
    EXECUTE IMMEDIATE q'~ALTER TABLE events ADD (
    context_operation_key RAW(64) GENERATED ALWAYS AS (
        CASE WHEN event_type='kernel.context.operation.started' THEN
            CAST(context_operation_coordinate(JSON_VALUE(payload_json,'$.conversation_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.model_target.provider_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.model_target.connection_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.model_target.model_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.model_target.revision.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.compaction_provider_id.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.compaction_revision.stringOnly()' RETURNING CLOB),JSON_VALUE(payload_json,'$.profile_revision.stringOnly()' RETURNING CLOB)) AS RAW(64))
        END
    ) VIRTUAL
)~';
    EXECUTE IMMEDIATE 'ALTER PROCEDURE scoped_fact_touch COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_order_insert COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER events_append_only COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER conversation_relevance_event COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER native_stat_observation_source COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_projection_abandonment_fact_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6746CFA6BDC1 COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER retained_fact_event_change COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER scoped_grant_fact_change COMPILE';
END;
/
CREATE INDEX events_context_operation_binding ON events(context_operation_key,sequence DESC)
/
