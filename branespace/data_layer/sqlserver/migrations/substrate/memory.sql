CREATE TABLE memory_revectorization_job_authorizations (
    creation_order BIGINT IDENTITY(1,1),
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_scope_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authorization_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(authorization_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_activated_manifest_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(provider_activated_manifest_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_runtime_artifact_revision nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(provider_runtime_artifact_revision,'^sha256:[0-9a-f]{64}$','c')),
    memory_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(memory_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    authority_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(authority_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    last_acquired_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    cancel_requested_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    cutover_reserved_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    invalidated_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    authority_scope_schema_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (authority_scope_schema_id='memory.revectorize.authority_scope.v1'),
    binding_schema_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (binding_schema_id='memory.revectorize.binding.v1'),
    authorization_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(authorization_json,VALUE)=1),
    state nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','cancel_requested','cutover_reserved','invalidated')),
    acquisition_generation BIGINT DEFAULT 0 NOT NULL CHECK (acquisition_generation BETWEEN 0 AND 9223372036854775807),
    FOREIGN KEY (job_id) REFERENCES jobs(id)
)
/
CREATE UNIQUE INDEX memory_revectorization_job_authorizations_u1 ON memory_revectorization_job_authorizations(creation_order) WHERE creation_order IS NOT NULL
/
CREATE INDEX memory_authorizations_state ON memory_revectorization_job_authorizations (state,
    job_id)
/
