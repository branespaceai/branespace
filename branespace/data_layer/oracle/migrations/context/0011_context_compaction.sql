-- Each receipt includes the table change and recompilation of its exact
-- mutation-clock trigger. Oracle invalidates that trigger on ADD COLUMN.
-- An interrupted block retains its started receipt for explicit recovery.
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE agent_run_model_only_composition_presets ADD (
        compaction_provider_id VARCHAR2(255 BYTE),
        compaction_provider_plugin_id VARCHAR2(255 BYTE),
        CONSTRAINT ctx_model_profile_pair CHECK (
            (compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL)
            OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL)
        ))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_5F6AD26F8682 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE agent_run_sequential_composition_presets ADD (
        compaction_provider_id VARCHAR2(255 BYTE),
        compaction_provider_plugin_id VARCHAR2(255 BYTE),
        CONSTRAINT ctx_agent_profile_pair CHECK (
            (compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL)
            OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL)
        ))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_200476E17811 COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE captured_model_profile_revisions ADD (
        compaction_provider_id VARCHAR2(255 BYTE),
        compaction_provider_plugin_id VARCHAR2(255 BYTE),
        CONSTRAINT ctx_captured_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL)))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_5C2693F1256C COMPILE';
END;
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE routing_profiles ADD (
        compaction_provider_id VARCHAR2(255 BYTE),
        compaction_provider_plugin_id VARCHAR2(255 BYTE),
        context_strategy VARCHAR2(255 BYTE) DEFAULT ''compact'' NOT NULL CHECK (context_strategy IN (''compact'',''recent'')),
        recent_context_tokens NUMBER(19) DEFAULT 20000 NOT NULL CHECK (recent_context_tokens >= 1),
        preparation_timeout_seconds NUMBER(19) DEFAULT 300 NOT NULL CHECK (preparation_timeout_seconds >= 1 AND preparation_timeout_seconds <= 3600),
        CONSTRAINT ctx_router_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL)))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_1C6797472C81 COMPILE';
END;
/
