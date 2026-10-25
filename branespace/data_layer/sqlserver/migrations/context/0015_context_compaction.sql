-- Append-only Profile compaction selection; the pre-release baseline is unchanged.

ALTER TABLE agent_run_model_only_composition_presets ADD compaction_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE agent_run_model_only_composition_presets ADD compaction_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE agent_run_model_only_composition_presets ADD CONSTRAINT ctx_model_profile_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL))
/
ALTER TABLE agent_run_sequential_composition_presets ADD compaction_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE agent_run_sequential_composition_presets ADD compaction_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE agent_run_sequential_composition_presets ADD CONSTRAINT ctx_agent_profile_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL))
/
ALTER TABLE captured_model_profile_revisions ADD compaction_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE captured_model_profile_revisions ADD compaction_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE captured_model_profile_revisions ADD CONSTRAINT ctx_captured_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL))
/
ALTER TABLE routing_profiles ADD compaction_provider_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE routing_profiles ADD compaction_provider_plugin_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NULL
/
ALTER TABLE routing_profiles ADD context_strategy NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT 'compact' NOT NULL CHECK (context_strategy IN ('compact','recent'))
/
ALTER TABLE routing_profiles ADD recent_context_tokens BIGINT DEFAULT 20000 NOT NULL CHECK (recent_context_tokens >= 1)
/
ALTER TABLE routing_profiles ADD preparation_timeout_seconds BIGINT DEFAULT 300 NOT NULL CHECK (preparation_timeout_seconds >= 1 AND preparation_timeout_seconds <= 3600)
/
ALTER TABLE routing_profiles ADD CONSTRAINT ctx_router_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL))
/
