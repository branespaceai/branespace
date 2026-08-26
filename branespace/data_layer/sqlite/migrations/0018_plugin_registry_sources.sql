CREATE TABLE plugin_registry_sources (
    source_id TEXT PRIMARY KEY CHECK (
        typeof(source_id) = 'text'
        AND length(source_id) = 48
        AND substr(source_id, 1, 16) = 'registry_source_'
        AND substr(source_id, 17) NOT GLOB '*[^0123456789abcdef]*'
    ),
    kind TEXT NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id TEXT NOT NULL CHECK (
        typeof(registry_id) = 'text'
        AND length(CAST(registry_id AS BLOB)) BETWEEN 1 AND 255
        AND registry_id = trim(registry_id)
        AND instr(registry_id, char(0)) = 0
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    base_url TEXT NOT NULL CHECK (
        typeof(base_url) = 'text'
        AND length(CAST(base_url AS BLOB)) BETWEEN 1 AND 2048
        AND base_url = trim(base_url)
        AND substr(base_url, -1) <> '/'
        AND instr(base_url, char(0)) = 0
    ),
    api_base_url TEXT NOT NULL CHECK (
        typeof(api_base_url) = 'text'
        AND length(CAST(api_base_url AS BLOB)) BETWEEN 1 AND 2048
        AND api_base_url = trim(api_base_url)
        AND substr(api_base_url, -1) <> '/'
        AND instr(api_base_url, char(0)) = 0
    ),
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access INTEGER NOT NULL CHECK (
        typeof(anonymous_access) = 'integer' AND anonymous_access = 1
    ),
    enabled INTEGER NOT NULL CHECK (typeof(enabled) = 'integer' AND enabled IN (0, 1)),
    priority INTEGER NOT NULL CHECK (
        typeof(priority) = 'integer' AND priority BETWEEN 0 AND 1000
    ),
    allow_insecure_http INTEGER NOT NULL CHECK (
        typeof(allow_insecure_http) = 'integer' AND allow_insecure_http IN (0, 1)
    ),
    identity_digest TEXT NOT NULL CHECK (
        typeof(identity_digest) = 'text'
        AND length(identity_digest) = 71
        AND substr(identity_digest, 1, 7) = 'sha256:'
        AND substr(identity_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    revision TEXT NOT NULL UNIQUE CHECK (
        typeof(revision) = 'text'
        AND length(revision) = 36
        AND substr(revision, 1, 4) = 'rev_'
        AND substr(revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (substr(base_url, 1, 7) = 'http://' AND allow_insecure_http = 1)
        OR (substr(base_url, 1, 8) = 'https://' AND allow_insecure_http = 0)
    ),
    CHECK (kind <> 'official' OR substr(base_url, 1, 8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
);

CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (base_url)
WHERE status = 'active';

CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (registry_id)
WHERE status = 'active';

CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id);

CREATE TABLE plugin_registry_source_trusted_keys (
    source_id TEXT NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id TEXT NOT NULL CHECK (
        typeof(key_id) = 'text'
        AND length(CAST(key_id AS BLOB)) BETWEEN 1 AND 128
        AND key_id = trim(key_id)
        AND instr(key_id, char(0)) = 0
    ),
    algorithm TEXT NOT NULL CHECK (algorithm = 'ed25519'),
    public_key TEXT NOT NULL CHECK (
        typeof(public_key) = 'text'
        AND length(CAST(public_key AS BLOB)) BETWEEN 1 AND 683
        AND instr(public_key, char(0)) = 0
    ),
    fingerprint TEXT NOT NULL CHECK (
        typeof(fingerprint) = 'text'
        AND length(fingerprint) = 71
        AND substr(fingerprint, 1, 7) = 'sha256:'
        AND substr(fingerprint, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
);

CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id);
