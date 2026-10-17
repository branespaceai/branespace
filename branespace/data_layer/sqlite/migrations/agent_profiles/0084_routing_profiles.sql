CREATE TABLE routing_profiles (
    profile_id TEXT PRIMARY KEY NOT NULL,
    revision TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('active','deleted')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    display_name TEXT NOT NULL CHECK (length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128),
    router_provider_id TEXT NOT NULL CHECK (length(CAST(router_provider_id AS BLOB)) BETWEEN 1 AND 255),
    router_plugin_id TEXT NOT NULL CHECK (length(CAST(router_plugin_id AS BLOB)) BETWEEN 1 AND 255),
    router_manifest_digest TEXT NOT NULL CHECK (length(CAST(router_manifest_digest AS BLOB)) BETWEEN 1 AND 71),
    router_runtime_artifact_revision TEXT NOT NULL CHECK (length(CAST(router_runtime_artifact_revision AS BLOB)) BETWEEN 1 AND 255),
    router_settings_revision TEXT CHECK (length(CAST(router_settings_revision AS BLOB)) BETWEEN 1 AND 255),
    source_event_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
);
CREATE INDEX routing_profile_events ON events(source, json_extract(payload_json, '$.profile_id'), sequence)
WHERE source = 'kernel.profile.routing_presets';
