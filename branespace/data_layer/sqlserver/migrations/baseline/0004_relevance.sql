CREATE TABLE relevance_query_operations (
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    operation_nonce nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_kind nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    route_key_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(route_key_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    operation_route_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(operation_route_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    source_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((source_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    authority_id nvarchar(511) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((authority_id)+N'#')-1) BETWEEN 3 AND 511),
    caller_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((caller_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    purpose_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((purpose_id)+N'#')-1) BETWEEN 1 AND 255),
    focus_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(focus_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    authority_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(authority_scope_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((failure_code)+N'#')-1) BETWEEN 1 AND 255),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((created_at)+N'#')-1) > 0),
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ((LEN((updated_at)+N'#')-1) > 0),
    nonce_consumed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((nonce_consumed_at)+N'#')-1) > 0),
    terminal_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((terminal_at)+N'#')-1) > 0),
    focus_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    availability_proven TINYINT DEFAULT 0 NOT NULL CHECK (availability_proven IN (0,1)),
    provider_plugin_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 CHECK ((LEN((provider_plugin_id)+N'#')-1) BETWEEN 1 AND 255),
    CHECK (REGEXP_LIKE(operation_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(operation_nonce, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(runtime_generation, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (REGEXP_LIKE(focus_session_id, '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', 'c')),
    CHECK (
        (state = 'prepared' AND nonce_consumed_at IS NULL AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'in_flight' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NULL AND failure_code IS NULL)
        OR (state = 'succeeded' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NULL)
        OR (state = 'failed' AND nonce_consumed_at IS NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'outcome_unknown' AND authority_scope_digest IS NOT NULL AND nonce_consumed_at IS NOT NULL
            AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
        OR (state = 'response_rejected' AND operation_kind = 'query' AND authority_scope_digest IS NOT NULL
            AND nonce_consumed_at IS NOT NULL AND terminal_at IS NOT NULL AND failure_code IS NOT NULL)
    ),
    CHECK (
        availability_proven=0 OR (state = 'succeeded' AND operation_kind = 'query')
    )
)
/
CREATE UNIQUE INDEX relevance_query_operations_u1 ON relevance_query_operations(operation_nonce)
/
CREATE UNIQUE INDEX relevance_query_operations_active_route_idx ON relevance_query_operations(route_key_digest) WHERE state IN ('prepared','in_flight')
/
CREATE INDEX relevance_query_operations_runtime_state_idx ON relevance_query_operations (runtime_generation,
    state)
/
CREATE TABLE conversation_relevance_messages (
    message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (DATALENGTH(message_id)<=72),
    conversation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    role nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (role IN ('user','assistant')),
    eligible TINYINT NOT NULL CHECK (eligible IN (0,1)),
    source_event_sequence BIGINT NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence),
    FOREIGN KEY (changed_event_sequence) REFERENCES events(sequence)
)
/
CREATE INDEX conversation_relevance_messages_focus_idx ON conversation_relevance_messages (conversation_id,
    eligible,
    message_id)
/
CREATE TABLE conversation_relevance_changes (
    corpus_revision BIGINT PRIMARY KEY NONCLUSTERED CHECK (corpus_revision>0),
    message_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(message_id)<=72),
    source_event_sequence BIGINT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES conversation_relevance_messages(message_id),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX conversation_relevance_changes_u1 ON conversation_relevance_changes(message_id,source_event_sequence)
/
CREATE INDEX conversation_relevance_changes_message_idx ON conversation_relevance_changes (message_id,
    corpus_revision DESC)
/
CREATE TABLE feedback_assessments (
    assessment_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_authority_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    kind nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (assessment_id) REFERENCES branes(id),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence),
    CHECK (DATALENGTH(assessment_id)<=72)
)
/
CREATE INDEX feedback_assessments_context ON feedback_assessments(actor_id) INCLUDE(context_authority_id,context_brane_id,kind,assessment_id)
/
CREATE TABLE feedback_command_receipts (
    command_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    event_sequence BIGINT NOT NULL,
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    FOREIGN KEY (event_sequence) REFERENCES events(sequence)
)
/
CREATE TABLE plugin_domain_record_current (
    storage_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaration_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version_brane_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    summary nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    semantic_text nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence>0),
    created_event_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    changed_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    changed_event_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (changed_event_sequence>=created_event_sequence),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id)
)
/
CREATE UNIQUE INDEX plugin_domain_record_current_u1 ON plugin_domain_record_current(current_version_brane_id)
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current (lifecycle_state,
    changed_event_sequence DESC,
    record_id)
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
)
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY NONCLUSTERED CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX plugin_domain_record_corpus_events_u1 ON plugin_domain_record_corpus_events(source_event_sequence)
/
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
CREATE TABLE local_shell_browser_bindings (
    binding_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (REGEXP_LIKE(binding_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    binding_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(binding_brane_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    installation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(installation_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    actor_id nvarchar(19) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (actor_id='local.node.operator'),
    shell_origin nvarchar(22) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (
        REGEXP_LIKE(shell_origin,'^http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}$','c')
        AND CASE WHEN REGEXP_LIKE(SUBSTRING(shell_origin,18,2147483647),'^[0-9]{1,5}$','c') THEN TRY_CONVERT(bigint,SUBSTRING(shell_origin,18,2147483647)) END BETWEEN 1 AND 65535),
    credential_schema nvarchar(46) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (credential_schema='shell.browser_binding_credential.ecdsa_p256.v2'),
    public_spki_base64url nvarchar(122) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(public_spki_base64url,'^[A-Za-z0-9_-]{122}$','c')),
    registration_request_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(registration_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registration_grant_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(registration_grant_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    registered_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    registered_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(registered_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    lifecycle_state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (lifecycle_state IN ('active','revoked')),
    latest_lifecycle_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revocation_request_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(revocation_request_id,'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$','c')),
    revoked_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    revocation_reason_code nvarchar(21) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (revocation_reason_code IN (
        'user_requested','key_lost','origin_rebound','installation_replaced','credential_migrated')),
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(revoked_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    last_used_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (REGEXP_LIKE(last_used_at,'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$','c')),
    CHECK ((lifecycle_state='active' AND latest_lifecycle_event_id=registered_event_id
        AND revocation_request_id IS NULL AND revoked_event_id IS NULL
        AND revocation_reason_code IS NULL AND revoked_at IS NULL)
        OR (lifecycle_state='revoked' AND revocation_request_id IS NOT NULL
        AND revoked_event_id IS NOT NULL AND latest_lifecycle_event_id=revoked_event_id
        AND revocation_reason_code IS NOT NULL AND revoked_at IS NOT NULL)),
    FOREIGN KEY (binding_brane_id) REFERENCES branes(id),
    FOREIGN KEY (registered_event_id) REFERENCES events(id),
    FOREIGN KEY (latest_lifecycle_event_id) REFERENCES events(id),
    FOREIGN KEY (revoked_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(binding_brane_id)<=72)
)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u1 ON local_shell_browser_bindings(binding_brane_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u2 ON local_shell_browser_bindings(registration_request_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u3 ON local_shell_browser_bindings(registration_grant_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u4 ON local_shell_browser_bindings(registered_event_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u5 ON local_shell_browser_bindings(latest_lifecycle_event_id)
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u6 ON local_shell_browser_bindings(revocation_request_id) WHERE revocation_request_id IS NOT NULL
/
CREATE UNIQUE INDEX local_shell_browser_bindings_u7 ON local_shell_browser_bindings(revoked_event_id) WHERE revoked_event_id IS NOT NULL
/
CREATE INDEX shell_bindings_installation ON local_shell_browser_bindings (installation_id,
    lifecycle_state)
/
CREATE INDEX shell_bindings_origin ON local_shell_browser_bindings (installation_id,
    shell_origin,
    lifecycle_state)
/
CREATE TABLE native_stat_metrics (
    metric_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    label nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    unit nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    numeric_kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (numeric_kind IN ('integer','real'))
)
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    invocation_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE UNIQUE INDEX native_stat_observations_u1 ON native_stat_observations(invocation_id)
/
CREATE TABLE native_stat_values (
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    metric_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    value BIGINT NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    PRIMARY KEY NONCLUSTERED(source_event_id,metric_id),
    FOREIGN KEY (source_event_id) REFERENCES native_stat_observations(source_event_id),
    FOREIGN KEY (metric_id) REFERENCES native_stat_metrics(metric_id)
)
/
CREATE INDEX native_stat_values_metric ON native_stat_values (metric_id,
    source_event_id)
/
CREATE TABLE sqlserver_storage_changes (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
)
/
INSERT INTO sqlserver_storage_changes(singleton,revision) VALUES (1,0)
/
