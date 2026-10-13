CREATE TABLE relevance_host_projection_coordination (
    coordination_sequence BIGINT IDENTITY(1,1),
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    authorization_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(authorization_json,VALUE)=1),
    authorization_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_route_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    maintenance_route_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_authority_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_corpus_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_runtime_artifact_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    embedding_target_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    embedding_binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_generation BIGINT NOT NULL,
    target_generation_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    lifecycle_state nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    readiness_state nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    acquisition_generation BIGINT DEFAULT 0 NOT NULL,
    checkpoint_revision BIGINT DEFAULT 0 NOT NULL,
    target_revision BIGINT DEFAULT 0 NOT NULL,
    target_corpus_revision BIGINT NOT NULL,
    indexed_through_revision BIGINT DEFAULT 0 NOT NULL,
    coverage_state nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    settled_operation_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    settled_operation_kind nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8,
    settled_batch_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    provider_receipt_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    terminal_provider_outcome nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8,
    terminal_provider_outcome_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_operation_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_operation_kind nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_opening_acquisition_generation BIGINT,
    inflight_opening_checkpoint_revision BIGINT,
    inflight_opening_target_revision BIGINT,
    inflight_target_generation_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_base_generation_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_target_corpus_revision BIGINT,
    inflight_from_revision BIGINT,
    inflight_through_revision BIGINT,
    inflight_batch_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    inflight_opened_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    promotion_checkpoint_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    promotion_ranking_descriptor_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    promotion_corpus_revision BIGINT,
    created_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    last_acquired_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    promotion_reserved_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    promoted_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    invalidated_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
)
/
CREATE UNIQUE INDEX relevance_host_projection_coordination_u1 ON relevance_host_projection_coordination(coordination_sequence) WHERE coordination_sequence IS NOT NULL
/
CREATE UNIQUE INDEX relevance_host_projection_coordination_u2 ON relevance_host_projection_coordination(authorization_digest)
/
CREATE UNIQUE INDEX relevance_host_projection_coordination_u3 ON relevance_host_projection_coordination(target_generation_digest)
/
CREATE TABLE relevance_host_projection_abandonments (
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_receipt_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_runtime_artifact_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (event_id) REFERENCES events(id)
)
/
CREATE UNIQUE INDEX relevance_host_projection_abandonments_u1 ON relevance_host_projection_abandonments(event_id)
/
CREATE INDEX relevance_projection_recovery ON relevance_host_projection_coordination (lifecycle_state,
    job_id)
/
