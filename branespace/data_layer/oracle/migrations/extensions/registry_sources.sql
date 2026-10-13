-- ADR-129 registry-source facts belong to the selected Core store. These are
-- derived normalized projections; complete source snapshots remain in events.
CREATE TABLE plugin_registry_sources (
    source_id VARCHAR2(48 BYTE) PRIMARY KEY CHECK (REGEXP_LIKE(source_id,'^registry_source_[0-9a-f]{32}$','c')),
    kind VARCHAR2(8 BYTE) NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id VARCHAR2(255 BYTE) NOT NULL CHECK (
        LENGTHB(registry_id) BETWEEN 1 AND 255 AND registry_id = TRIM(registry_id)
    ),
    display_name VARCHAR2(128 BYTE) NOT NULL CHECK (
        LENGTHB(display_name) BETWEEN 1 AND 128 AND display_name = TRIM(display_name)
    ),
    base_url VARCHAR2(2048 BYTE) NOT NULL CHECK (
        LENGTHB(base_url) BETWEEN 1 AND 2048 AND base_url = TRIM(base_url)
        AND SUBSTR(base_url,-1) <> '/'
    ),
    api_base_url VARCHAR2(2048 BYTE) NOT NULL CHECK (
        LENGTHB(api_base_url) BETWEEN 1 AND 2048 AND api_base_url = TRIM(api_base_url)
        AND SUBSTR(api_base_url,-1) <> '/'
    ),
    protocol_version VARCHAR2(3 BYTE) NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access NUMBER(1) NOT NULL CHECK (anonymous_access=1),
    enabled NUMBER(1) NOT NULL CHECK (enabled IN (0,1)),
    priority NUMBER(4) NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http NUMBER(1) NOT NULL CHECK (allow_insecure_http IN (0,1)),
    identity_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(identity_digest,'^sha256:[0-9a-f]{64}$','c')),
    revision VARCHAR2(36 BYTE) NOT NULL UNIQUE CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    status VARCHAR2(21 BYTE) NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at VARCHAR2(24 BYTE) NOT NULL CHECK (
        REGEXP_LIKE(created_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    updated_at VARCHAR2(24 BYTE) NOT NULL CHECK (
        REGEXP_LIKE(updated_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    deleted_at VARCHAR2(24 BYTE) CHECK (
        deleted_at IS NULL
        OR REGEXP_LIKE(deleted_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (SUBSTR(base_url,1,7) = 'http://' AND allow_insecure_http=1)
        OR (SUBSTR(base_url,1,8) = 'https://' AND allow_insecure_http=0)
    ),
    CHECK (kind <> 'official' OR SUBSTR(base_url,1,8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
)
/

CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (CASE WHEN status='active' THEN base_url END)
/

CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (CASE WHEN status='active' THEN registry_id END)
/

CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id)
/

CREATE TABLE plugin_registry_source_trusted_keys (
    source_id VARCHAR2(48 BYTE) NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id VARCHAR2(128 BYTE) NOT NULL CHECK (
        LENGTHB(key_id) BETWEEN 1 AND 128 AND key_id = TRIM(key_id)
    ),
    algorithm VARCHAR2(7 BYTE) NOT NULL CHECK (algorithm = 'ed25519'),
    public_key VARCHAR2(683 BYTE) NOT NULL CHECK (LENGTHB(public_key) BETWEEN 1 AND 683),
    fingerprint VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(fingerprint,'^sha256:[0-9a-f]{64}$','c')),
    status VARCHAR2(21 BYTE) NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
)
/

CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id)
/
