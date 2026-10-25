-- Append-only Profile compaction selection; the pre-release baseline is unchanged.

ALTER TABLE agent_run_model_only_composition_presets ADD compaction_provider_id TEXT;

ALTER TABLE agent_run_model_only_composition_presets ADD compaction_provider_plugin_id TEXT CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL));

ALTER TABLE agent_run_sequential_composition_presets ADD compaction_provider_id TEXT;

ALTER TABLE agent_run_sequential_composition_presets ADD compaction_provider_plugin_id TEXT CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL));
ALTER TABLE captured_model_profile_revisions ADD compaction_provider_id TEXT;

ALTER TABLE captured_model_profile_revisions ADD compaction_provider_plugin_id TEXT CONSTRAINT ctx_captured_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL));

ALTER TABLE routing_profiles ADD compaction_provider_id TEXT;

ALTER TABLE routing_profiles ADD compaction_provider_plugin_id TEXT CONSTRAINT ctx_router_pair CHECK ((compaction_provider_id IS NULL AND compaction_provider_plugin_id IS NULL) OR (compaction_provider_id IS NOT NULL AND compaction_provider_plugin_id IS NOT NULL));

ALTER TABLE routing_profiles ADD context_strategy TEXT DEFAULT 'compact' NOT NULL CHECK (context_strategy IN ('compact','recent'));

ALTER TABLE routing_profiles ADD recent_context_tokens BIGINT DEFAULT 20000 NOT NULL CHECK (recent_context_tokens >= 1);

ALTER TABLE routing_profiles ADD preparation_timeout_seconds BIGINT DEFAULT 300 NOT NULL CHECK (preparation_timeout_seconds >= 1 AND preparation_timeout_seconds <= 3600);

