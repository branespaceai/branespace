-- ADR-129 registry-source facts belong to the selected Core store. These are
-- derived normalized projections; complete source snapshots remain in events.
CREATE TABLE plugin_registry_sources (
    source_id TEXT COLLATE "C" PRIMARY KEY CHECK (source_id ~ '^registry_source_[0-9a-f]{32}$'),
    kind TEXT NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(registry_id) BETWEEN 1 AND 255 AND registry_id = btrim(registry_id)
    ),
    display_name TEXT NOT NULL CHECK (
        octet_length(display_name) BETWEEN 1 AND 128 AND display_name = btrim(display_name)
    ),
    base_url TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(base_url) BETWEEN 1 AND 2048 AND base_url = btrim(base_url)
        AND right(base_url, 1) <> '/'
    ),
    api_base_url TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(api_base_url) BETWEEN 1 AND 2048 AND api_base_url = btrim(api_base_url)
        AND right(api_base_url, 1) <> '/'
    ),
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access BOOLEAN NOT NULL CHECK (anonymous_access),
    enabled BOOLEAN NOT NULL,
    priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http BOOLEAN NOT NULL,
    identity_digest TEXT NOT NULL CHECK (identity_digest ~ '^sha256:[0-9a-f]{64}$'),
    revision TEXT COLLATE "C" NOT NULL UNIQUE CHECK (revision ~ '^rev_[0-9a-f]{32}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT COLLATE "C" NOT NULL CHECK (
        created_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (
        updated_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    deleted_at TEXT COLLATE "C" CHECK (
        deleted_at IS NULL
        OR deleted_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (left(base_url, 7) = 'http://' AND allow_insecure_http)
        OR (left(base_url, 8) = 'https://' AND NOT allow_insecure_http)
    ),
    CHECK (kind <> 'official' OR left(base_url, 8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
);

CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (base_url) WHERE status = 'active';

CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (registry_id) WHERE status = 'active';

CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id);

CREATE TABLE plugin_registry_source_trusted_keys (
    source_id TEXT COLLATE "C" NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(key_id) BETWEEN 1 AND 128 AND key_id = btrim(key_id)
    ),
    algorithm TEXT NOT NULL CHECK (algorithm = 'ed25519'),
    public_key TEXT NOT NULL CHECK (octet_length(public_key) BETWEEN 1 AND 683),
    fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^sha256:[0-9a-f]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
);

CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id);

CREATE INDEX events_registry_source_history_idx
ON events ((payload_json::jsonb ->> 'source_id'), sequence)
WHERE (
    event_type IN (
        'kernel.plugin_registry_source.created',
        'kernel.plugin_registry_source.replaced',
        'kernel.plugin_registry_source.deleted'
    ) OR source = 'kernel.plugin_registry_sources'
);
