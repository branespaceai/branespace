-- Preserve unknown historical identity; never infer the provider from current
-- plugin settings or a similarly named route.
ALTER TABLE relevance_query_operations ADD COLUMN provider_plugin_id TEXT CHECK (
    provider_plugin_id IS NULL OR length(provider_plugin_id) BETWEEN 1 AND 255
);
