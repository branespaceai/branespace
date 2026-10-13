CREATE TABLE plugin_registry_sources (
    source_id nvarchar(48) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(source_id,'^registry_source_[0-9a-f]{32}$','c')),
    kind nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        DATALENGTH(CONVERT(varchar(max),registry_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 255 AND registry_id = TRIM(registry_id)
    ),
    display_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        DATALENGTH(CONVERT(varchar(max),display_name COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 128 AND display_name = TRIM(display_name)
    ),
    base_url nvarchar(2048) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        DATALENGTH(CONVERT(varchar(max),base_url COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 2048 AND base_url = TRIM(base_url)
        AND SUBSTRING(base_url,-1,2147483647) <> '/'
    ),
    api_base_url nvarchar(2048) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        DATALENGTH(CONVERT(varchar(max),api_base_url COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 2048 AND api_base_url = TRIM(api_base_url)
        AND SUBSTRING(api_base_url,-1,2147483647) <> '/'
    ),
    protocol_version nvarchar(3) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access TINYINT NOT NULL CHECK (anonymous_access=1),
    enabled TINYINT NOT NULL CHECK (enabled IN (0,1)),
    priority BIGINT NOT NULL CHECK (priority BETWEEN 0 AND 1000),
    allow_insecure_http TINYINT NOT NULL CHECK (allow_insecure_http IN (0,1)),
    identity_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(identity_digest,'^sha256:[0-9a-f]{64}$','c')),
    revision nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(revision,'^rev_[0-9a-f]{32}$','c')),
    status nvarchar(21) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        REGEXP_LIKE(created_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        REGEXP_LIKE(updated_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (
        deleted_at IS NULL
        OR REGEXP_LIKE(deleted_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url + '/api/registry/v1'),
    CHECK (
        (SUBSTRING(base_url,1,7) = 'http://' AND allow_insecure_http=1)
        OR (SUBSTRING(base_url,1,8) = 'https://' AND allow_insecure_http=0)
    ),
    CHECK (kind <> 'official' OR SUBSTRING(base_url,1,8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
)
/
CREATE UNIQUE INDEX plugin_registry_sources_u1 ON plugin_registry_sources(revision)
/
ALTER TABLE plugin_registry_sources ADD active_base_url_key AS CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),base_url))) PERSISTED
/
CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique ON plugin_registry_sources(active_base_url_key) WHERE status='active'
/
CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique ON plugin_registry_sources(registry_id) WHERE status='active'
/
CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id)
/
CREATE TABLE plugin_registry_source_trusted_keys (
    source_id nvarchar(48) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    key_id nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        DATALENGTH(CONVERT(varchar(max),key_id COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 128 AND key_id = TRIM(key_id)
    ),
    algorithm nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (algorithm = 'ed25519'),
    public_key nvarchar(683) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(CONVERT(varchar(max),public_key COLLATE Latin1_General_100_BIN2_UTF8)) BETWEEN 1 AND 683),
    fingerprint nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(fingerprint,'^sha256:[0-9a-f]{64}$','c')),
    status nvarchar(21) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY NONCLUSTERED (source_id, key_id),
    FOREIGN KEY (source_id) REFERENCES plugin_registry_sources(source_id)
)
/
CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id)
/
