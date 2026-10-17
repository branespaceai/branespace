CREATE TABLE routing_profiles (
    profile_id TEXT COLLATE "C" PRIMARY KEY,
    revision TEXT COLLATE "C" NOT NULL UNIQUE,
    status TEXT COLLATE "C" NOT NULL CHECK (status IN ('active','deleted')),
    created_at TEXT COLLATE "C" NOT NULL,
    updated_at TEXT COLLATE "C" NOT NULL,
    deleted_at TEXT COLLATE "C",
    display_name TEXT COLLATE "C" NOT NULL CHECK (octet_length(display_name) BETWEEN 1 AND 128),
    router_provider_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_provider_id) BETWEEN 1 AND 255),
    router_plugin_id TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_plugin_id) BETWEEN 1 AND 255),
    router_manifest_digest TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_manifest_digest) BETWEEN 1 AND 71),
    router_runtime_artifact_revision TEXT COLLATE "C" NOT NULL CHECK (octet_length(router_runtime_artifact_revision) BETWEEN 1 AND 255),
    router_settings_revision TEXT COLLATE "C" CHECK (octet_length(router_settings_revision) BETWEEN 1 AND 255),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (updated_at>=created_at),
    CHECK ((status='active' AND deleted_at IS NULL) OR (status='deleted' AND deleted_at IS NOT NULL AND deleted_at=updated_at))
);
CREATE INDEX routing_profile_events ON events (
    source, ((payload_json::jsonb->>'profile_id') COLLATE "C"), sequence
) WHERE source = 'kernel.profile.routing_presets';
