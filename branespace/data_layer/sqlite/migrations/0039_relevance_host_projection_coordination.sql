CREATE TABLE relevance_host_projection_coordination (
    job_id TEXT NOT NULL PRIMARY KEY
        CHECK (length(trim(job_id)) > 0 AND job_id = trim(job_id))
        REFERENCES jobs(id),
    authorization_json TEXT NOT NULL CHECK (
        json_valid(authorization_json)
        AND json_type(authorization_json) = 'object'
        AND json_extract(authorization_json, '$.schema_id')
            = 'relevance.projection.host_local.job_authorization.v1'
        AND json_extract(authorization_json, '$.schema_version') = 1
        AND json_extract(authorization_json, '$.job_id') = job_id
        AND json_extract(authorization_json, '$.job_type')
            = 'relevance.projection.host_local.v1'
    ),
    authorization_digest TEXT NOT NULL UNIQUE CHECK (
        length(authorization_digest) = 71
        AND substr(authorization_digest, 1, 7) = 'sha256:'
        AND substr(authorization_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    operation_route_digest TEXT NOT NULL CHECK (
        length(operation_route_digest) = 71
        AND substr(operation_route_digest, 1, 7) = 'sha256:'
        AND substr(operation_route_digest, 8) NOT GLOB '*[^0-9a-f]*'
        AND json_extract(authorization_json, '$.operation_route_digest')
            = operation_route_digest
    ),
    maintenance_route_digest TEXT NOT NULL CHECK (
        length(maintenance_route_digest) = 71
        AND substr(maintenance_route_digest, 1, 7) = 'sha256:'
        AND substr(maintenance_route_digest, 8) NOT GLOB '*[^0-9a-f]*'
        AND json_extract(authorization_json, '$.maintenance_route_digest')
            = maintenance_route_digest
    ),
    source_authority_id TEXT NOT NULL CHECK (
        length(trim(source_authority_id)) > 0
        AND source_authority_id = trim(source_authority_id)
        AND json_extract(authorization_json, '$.source_authority_id')
            = source_authority_id
    ),
    source_corpus_id TEXT NOT NULL CHECK (
        length(trim(source_corpus_id)) > 0
        AND source_corpus_id = trim(source_corpus_id)
        AND json_extract(authorization_json, '$.source_corpus_id') = source_corpus_id
    ),
    provider_id TEXT NOT NULL CHECK (
        length(trim(provider_id)) > 0
        AND provider_id = trim(provider_id)
        AND json_extract(authorization_json, '$.provider_id') = provider_id
    ),
    provider_plugin_id TEXT NOT NULL CHECK (
        length(trim(provider_plugin_id)) > 0
        AND provider_plugin_id = trim(provider_plugin_id)
        AND json_extract(authorization_json, '$.provider_plugin_id') = provider_plugin_id
    ),
    provider_runtime_artifact_digest TEXT NOT NULL CHECK (
        length(provider_runtime_artifact_digest) = 71
        AND substr(provider_runtime_artifact_digest, 1, 7) = 'sha256:'
        AND substr(provider_runtime_artifact_digest, 8) NOT GLOB '*[^0-9a-f]*'
        AND json_extract(authorization_json, '$.provider_runtime_artifact_digest')
            = provider_runtime_artifact_digest
    ),
    embedding_target_digest TEXT NOT NULL CHECK (
        length(embedding_target_digest) = 71
        AND substr(embedding_target_digest, 1, 7) = 'sha256:'
        AND substr(embedding_target_digest, 8) NOT GLOB '*[^0-9a-f]*'
        AND json_extract(authorization_json, '$.embedding_target_digest')
            = embedding_target_digest
    ),
    embedding_binding_digest TEXT NOT NULL CHECK (
        length(embedding_binding_digest) = 71
        AND substr(embedding_binding_digest, 1, 7) = 'sha256:'
        AND substr(embedding_binding_digest, 8) NOT GLOB '*[^0-9a-f]*'
        AND json_extract(authorization_json, '$.embedding_binding_digest')
            = embedding_binding_digest
    ),
    target_generation INTEGER NOT NULL CHECK (
        target_generation > 0
        AND target_generation <= 9007199254740991
        AND json_extract(authorization_json, '$.target_generation.generation')
            = target_generation
    ),
    target_generation_digest TEXT NOT NULL UNIQUE CHECK (
        length(target_generation_digest) = 71
        AND substr(target_generation_digest, 1, 7) = 'sha256:'
        AND substr(target_generation_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    lifecycle_state TEXT NOT NULL CHECK (
        lifecycle_state IN (
            'active', 'promotion_reserved', 'promoted', 'invalidated', 'outcome_unknown'
        )
    ),
    readiness_state TEXT NOT NULL CHECK (
        readiness_state IN ('indexing', 'degraded', 'ready', 'unavailable')
    ),
    acquisition_generation INTEGER NOT NULL DEFAULT 0 CHECK (
        acquisition_generation >= 0
        AND acquisition_generation <= 9007199254740991
    ),
    checkpoint_revision INTEGER NOT NULL DEFAULT 0 CHECK (
        checkpoint_revision >= 0
        AND checkpoint_revision <= 9007199254740991
    ),
    target_revision INTEGER NOT NULL DEFAULT 0 CHECK (
        target_revision >= 0
        AND target_revision <= 9007199254740991
    ),
    target_corpus_revision INTEGER NOT NULL CHECK (
        target_corpus_revision >= 0
        AND target_corpus_revision <= 9007199254740991
    ),
    indexed_through_revision INTEGER NOT NULL DEFAULT 0 CHECK (
        indexed_through_revision >= 0
        AND indexed_through_revision <= target_corpus_revision
    ),
    coverage_state TEXT NOT NULL CHECK (
        coverage_state IN ('lagging', 'partial', 'complete')
        AND (
            (coverage_state = 'complete' AND indexed_through_revision = target_corpus_revision)
            OR (coverage_state = 'lagging' AND indexed_through_revision < target_corpus_revision)
            OR coverage_state = 'partial'
        )
    ),
    settled_operation_id TEXT,
    settled_operation_kind TEXT CHECK (
        settled_operation_kind IS NULL
        OR settled_operation_kind IN ('seed', 'apply', 'finalize')
    ),
    settled_batch_digest TEXT CHECK (
        settled_batch_digest IS NULL
        OR (
            length(settled_batch_digest) = 71
            AND substr(settled_batch_digest, 1, 7) = 'sha256:'
            AND substr(settled_batch_digest, 8) NOT GLOB '*[^0-9a-f]*'
        )
    ),
    provider_receipt_digest TEXT CHECK (
        provider_receipt_digest IS NULL
        OR (
            length(provider_receipt_digest) = 71
            AND substr(provider_receipt_digest, 1, 7) = 'sha256:'
            AND substr(provider_receipt_digest, 8) NOT GLOB '*[^0-9a-f]*'
        )
    ),
    terminal_provider_outcome TEXT CHECK (
        terminal_provider_outcome IS NULL
        OR terminal_provider_outcome IN ('not_committed', 'outcome_unknown')
    ),
    terminal_provider_outcome_digest TEXT CHECK (
        terminal_provider_outcome_digest IS NULL
        OR (
            length(terminal_provider_outcome_digest) = 71
            AND substr(terminal_provider_outcome_digest, 1, 7) = 'sha256:'
            AND substr(terminal_provider_outcome_digest, 8) NOT GLOB '*[^0-9a-f]*'
        )
    ),
    inflight_operation_id TEXT,
    inflight_operation_kind TEXT CHECK (
        inflight_operation_kind IS NULL
        OR inflight_operation_kind IN ('seed', 'apply', 'finalize')
    ),
    inflight_opening_acquisition_generation INTEGER,
    inflight_opening_checkpoint_revision INTEGER,
    inflight_opening_target_revision INTEGER,
    inflight_target_generation_digest TEXT,
    inflight_base_generation_digest TEXT,
    inflight_target_corpus_revision INTEGER,
    inflight_from_revision INTEGER,
    inflight_through_revision INTEGER,
    inflight_batch_digest TEXT,
    inflight_opened_at TEXT,
    promotion_checkpoint_digest TEXT,
    promotion_ranking_descriptor_digest TEXT,
    promotion_corpus_revision INTEGER,
    created_at TEXT NOT NULL CHECK (
        length(trim(created_at)) > 0 AND created_at = trim(created_at)
    ),
    updated_at TEXT NOT NULL CHECK (
        length(trim(updated_at)) > 0 AND updated_at = trim(updated_at)
    ),
    last_acquired_at TEXT CHECK (
        last_acquired_at IS NULL
        OR (length(trim(last_acquired_at)) > 0 AND last_acquired_at = trim(last_acquired_at))
    ),
    promotion_reserved_at TEXT CHECK (
        promotion_reserved_at IS NULL
        OR (
            length(trim(promotion_reserved_at)) > 0
            AND promotion_reserved_at = trim(promotion_reserved_at)
        )
    ),
    promoted_at TEXT CHECK (
        promoted_at IS NULL
        OR (length(trim(promoted_at)) > 0 AND promoted_at = trim(promoted_at))
    ),
    invalidated_at TEXT CHECK (
        invalidated_at IS NULL
        OR (length(trim(invalidated_at)) > 0 AND invalidated_at = trim(invalidated_at))
    ),
    CHECK ((acquisition_generation = 0) = (last_acquired_at IS NULL)),
    CHECK (
        (
            terminal_provider_outcome IS NULL
            AND terminal_provider_outcome_digest IS NULL
        )
        OR (
            inflight_operation_id IS NOT NULL
            AND terminal_provider_outcome_digest IS NOT NULL
            AND (
                (
                    lifecycle_state = 'invalidated'
                    AND terminal_provider_outcome = 'not_committed'
                )
                OR (
                    lifecycle_state = 'outcome_unknown'
                    AND terminal_provider_outcome = 'outcome_unknown'
                )
            )
        )
    ),
    CHECK (
        (
            settled_operation_id IS NULL
            AND settled_operation_kind IS NULL
            AND settled_batch_digest IS NULL
            AND provider_receipt_digest IS NULL
        )
        OR (
            settled_operation_id IS NOT NULL
            AND length(trim(settled_operation_id)) > 0
            AND settled_operation_kind IS NOT NULL
            AND provider_receipt_digest IS NOT NULL
            AND (
                (settled_operation_kind = 'apply' AND settled_batch_digest IS NOT NULL)
                OR (
                    settled_operation_kind IN ('seed', 'finalize')
                    AND settled_batch_digest IS NULL
                )
            )
        )
    ),
    CHECK (
        (
            inflight_operation_id IS NULL
            AND inflight_operation_kind IS NULL
            AND inflight_opening_acquisition_generation IS NULL
            AND inflight_opening_checkpoint_revision IS NULL
            AND inflight_opening_target_revision IS NULL
            AND inflight_target_generation_digest IS NULL
            AND inflight_base_generation_digest IS NULL
            AND inflight_target_corpus_revision IS NULL
            AND inflight_from_revision IS NULL
            AND inflight_through_revision IS NULL
            AND inflight_batch_digest IS NULL
            AND inflight_opened_at IS NULL
        )
        OR (
            inflight_operation_id IS NOT NULL
            AND length(trim(inflight_operation_id)) > 0
            AND inflight_operation_kind IS NOT NULL
            AND inflight_opening_acquisition_generation > 0
            AND inflight_opening_acquisition_generation <= acquisition_generation
            AND inflight_opening_checkpoint_revision = checkpoint_revision
            AND inflight_opening_target_revision <= target_revision
            AND inflight_target_generation_digest = target_generation_digest
            AND inflight_base_generation_digest IS json_extract(
                authorization_json,
                '$.base_generation_digest'
            )
            AND inflight_target_corpus_revision >= 0
            AND inflight_target_corpus_revision <= target_corpus_revision
            AND inflight_from_revision >= 0
            AND inflight_through_revision >= inflight_from_revision
            AND inflight_opened_at IS NOT NULL
            AND length(trim(inflight_opened_at)) > 0
            AND (
                (
                    inflight_operation_kind = 'seed'
                    AND inflight_from_revision = 0
                    AND inflight_batch_digest IS NULL
                )
                OR (
                    inflight_operation_kind = 'apply'
                    AND inflight_from_revision > 0
                    AND inflight_through_revision <= inflight_target_corpus_revision
                    AND inflight_batch_digest IS NOT NULL
                )
                OR (
                    inflight_operation_kind = 'finalize'
                    AND inflight_from_revision = inflight_target_corpus_revision
                    AND inflight_through_revision = inflight_target_corpus_revision
                    AND inflight_batch_digest IS NULL
                )
            )
        )
    ),
    CHECK (
        (promotion_checkpoint_digest IS NULL)
            = (promotion_ranking_descriptor_digest IS NULL)
        AND (promotion_checkpoint_digest IS NULL)
            = (promotion_corpus_revision IS NULL)
        AND (promotion_checkpoint_digest IS NULL)
            = (promotion_reserved_at IS NULL)
    ),
    CHECK (
        (
            lifecycle_state = 'active'
            AND (
                (readiness_state = 'indexing' AND coverage_state IN ('lagging', 'complete'))
                OR (readiness_state = 'degraded' AND coverage_state = 'partial')
            )
            AND promotion_checkpoint_digest IS NULL
            AND promoted_at IS NULL
            AND invalidated_at IS NULL
        )
        OR (
            lifecycle_state = 'promotion_reserved'
            AND readiness_state = 'indexing'
            AND promotion_checkpoint_digest IS NOT NULL
            AND promoted_at IS NULL
            AND invalidated_at IS NULL
            AND inflight_operation_id IS NULL
            AND settled_operation_kind = 'finalize'
            AND coverage_state = 'complete'
            AND promotion_corpus_revision = target_corpus_revision
        )
        OR (
            lifecycle_state = 'promoted'
            AND readiness_state = 'ready'
            AND promotion_checkpoint_digest IS NOT NULL
            AND promoted_at IS NOT NULL
            AND invalidated_at IS NULL
            AND inflight_operation_id IS NULL
            AND settled_operation_kind = 'finalize'
            AND coverage_state = 'complete'
            AND promotion_corpus_revision = target_corpus_revision
        )
        OR (
            lifecycle_state = 'invalidated'
            AND readiness_state = 'unavailable'
            AND invalidated_at IS NOT NULL
        )
        OR (
            lifecycle_state = 'outcome_unknown'
            AND readiness_state = 'unavailable'
            AND invalidated_at IS NULL
            AND promoted_at IS NULL
            AND promotion_checkpoint_digest IS NULL
            AND inflight_operation_id IS NOT NULL
            AND terminal_provider_outcome = 'outcome_unknown'
            AND terminal_provider_outcome_digest IS NOT NULL
        )
    )
);

CREATE UNIQUE INDEX relevance_host_projection_one_build_per_source_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    json_extract(authorization_json, '$.source_plugin_id')
)
WHERE lifecycle_state IN ('active', 'promotion_reserved', 'outcome_unknown');

CREATE UNIQUE INDEX relevance_host_projection_source_provider_generation_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    json_extract(authorization_json, '$.source_plugin_id'),
    provider_plugin_id,
    provider_id,
    target_generation
);

CREATE UNIQUE INDEX relevance_host_projection_one_promoted_per_source_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    json_extract(authorization_json, '$.source_plugin_id')
)
WHERE lifecycle_state = 'promoted';

CREATE INDEX relevance_host_projection_recovery_idx
ON relevance_host_projection_coordination (
    lifecycle_state,
    last_acquired_at,
    created_at,
    job_id
);

CREATE INDEX events_source_sequence_idx ON events (source, sequence);

CREATE TRIGGER relevance_host_projection_insert_guard
BEFORE INSERT ON relevance_host_projection_coordination
WHEN NEW.lifecycle_state != 'active'
    OR NEW.readiness_state != 'indexing'
    OR NEW.acquisition_generation != 0
    OR NEW.checkpoint_revision != 0
    OR NEW.target_revision != 0
    OR NEW.indexed_through_revision != 0
    OR NEW.coverage_state != CASE
        WHEN NEW.target_corpus_revision = 0 THEN 'complete'
        ELSE 'lagging'
    END
    OR NEW.settled_operation_id IS NOT NULL
    OR NEW.inflight_operation_id IS NOT NULL
    OR NEW.terminal_provider_outcome IS NOT NULL
    OR NEW.terminal_provider_outcome_digest IS NOT NULL
    OR NEW.promotion_checkpoint_digest IS NOT NULL
    OR NEW.last_acquired_at IS NOT NULL
    OR NEW.promotion_reserved_at IS NOT NULL
    OR NEW.promoted_at IS NOT NULL
    OR NEW.invalidated_at IS NOT NULL
    OR NEW.created_at IS NOT NEW.updated_at
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection must begin active');
END;

CREATE TRIGGER relevance_host_projection_insert_job_guard
BEFORE INSERT ON relevance_host_projection_coordination
WHEN (SELECT COUNT(*) FROM json_each(NEW.authorization_json)) != 24
    OR NOT EXISTS (
        SELECT 1
        FROM jobs
        WHERE jobs.id = NEW.job_id
            AND jobs.job_type = 'relevance.projection.host_local.v1'
            AND jobs.state IN ('queued', 'running')
            AND json_valid(jobs.payload_json)
            AND json_type(jobs.payload_json) = 'object'
            AND (SELECT COUNT(*) FROM json_each(jobs.payload_json)) = 24
            AND json_extract(jobs.payload_json, '$.schema_id')
                = 'relevance.projection.host_local.job_metadata.v1'
            AND json_extract(jobs.payload_json, '$.schema_version') = 1
            AND json_extract(jobs.payload_json, '$.job_type')
                = 'relevance.projection.host_local.v1'
            AND json_extract(jobs.payload_json, '$.operation_route_digest')
                = NEW.operation_route_digest
            AND json_extract(jobs.payload_json, '$.maintenance_route_digest')
                = NEW.maintenance_route_digest
            AND json_extract(jobs.payload_json, '$.source_authority_id')
                = NEW.source_authority_id
            AND json_extract(jobs.payload_json, '$.source_corpus_id')
                = NEW.source_corpus_id
            AND json_extract(jobs.payload_json, '$.privacy_scope_digest')
                = json_extract(NEW.authorization_json, '$.privacy_scope_digest')
            AND json_extract(jobs.payload_json, '$.tenant_scope_digest')
                = json_extract(NEW.authorization_json, '$.tenant_scope_digest')
            AND json_extract(jobs.payload_json, '$.source_plugin_id')
                = json_extract(NEW.authorization_json, '$.source_plugin_id')
            AND json_extract(jobs.payload_json, '$.facet_set')
                = json_extract(NEW.authorization_json, '$.facet_set')
            AND json_extract(jobs.payload_json, '$.provider_id') = NEW.provider_id
            AND json_extract(jobs.payload_json, '$.provider_plugin_id')
                = NEW.provider_plugin_id
            AND json_extract(jobs.payload_json, '$.provider_runtime_artifact_digest')
                = NEW.provider_runtime_artifact_digest
            AND json_extract(jobs.payload_json, '$.embedding_target_digest')
                = NEW.embedding_target_digest
            AND json_extract(jobs.payload_json, '$.embedding_binding_digest')
                = NEW.embedding_binding_digest
            AND json_extract(jobs.payload_json, '$.target_generation')
                = json_extract(NEW.authorization_json, '$.target_generation')
            AND json_extract(jobs.payload_json, '$.base_generation')
                IS json_extract(NEW.authorization_json, '$.base_generation')
            AND json_extract(jobs.payload_json, '$.base_generation_digest')
                IS json_extract(NEW.authorization_json, '$.base_generation_digest')
            AND json_extract(jobs.payload_json, '$.ranking_descriptor')
                = json_extract(NEW.authorization_json, '$.ranking_descriptor')
            AND json_extract(jobs.payload_json, '$.maintenance_authority_scope_schema_id')
                = 'relevance.projection.host_local.maintenance_authority_scope.v1'
            AND json_extract(jobs.payload_json, '$.maintenance_authority_scope_digest')
                = json_extract(
                    NEW.authorization_json,
                    '$.maintenance_authority_scope_digest'
                )
            AND json_type(jobs.payload_json, '$.payload_persisted') = 'false'
            AND json_type(jobs.payload_json, '$.response_data_persisted') = 'false'
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection requires its exact live Job');
END;

CREATE TRIGGER relevance_host_projection_insert_generation_guard
BEFORE INSERT ON relevance_host_projection_coordination
WHEN EXISTS (
        SELECT 1
        FROM relevance_host_projection_coordination AS prior
        WHERE prior.maintenance_route_digest = NEW.maintenance_route_digest
            AND prior.target_generation >= NEW.target_generation
    )
    OR NOT (
        (
            json_type(NEW.authorization_json, '$.base_generation') = 'null'
            AND json_type(NEW.authorization_json, '$.base_generation_digest') = 'null'
            AND json_type(
                NEW.authorization_json,
                '$.target_generation.base_generation_digest'
            ) = 'null'
        )
        OR (
            json_type(NEW.authorization_json, '$.base_generation') = 'object'
            AND (
                SELECT COUNT(*)
                FROM json_each(NEW.authorization_json, '$.base_generation')
            ) = 11
            AND json_type(NEW.authorization_json, '$.base_generation_digest') = 'text'
            AND json_extract(
                NEW.authorization_json,
                '$.target_generation.base_generation_digest'
            ) = json_extract(NEW.authorization_json, '$.base_generation_digest')
            AND json_extract(
                NEW.authorization_json,
                '$.base_generation.maintenance_route_digest'
            ) = NEW.maintenance_route_digest
            AND json_extract(
                NEW.authorization_json,
                '$.base_generation.projection_space_digest'
            ) = json_extract(
                NEW.authorization_json,
                '$.target_generation.projection_space_digest'
            )
            AND json_extract(NEW.authorization_json, '$.base_generation.generation')
                < NEW.target_generation
            AND json_extract(
                NEW.authorization_json,
                '$.base_generation.indexed_through_revision'
            ) <= NEW.target_corpus_revision
            AND EXISTS (
                SELECT 1
                FROM relevance_host_projection_coordination AS base
                WHERE base.job_id = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.job_id'
                    )
                    AND base.lifecycle_state = 'promoted'
                    AND base.maintenance_route_digest = NEW.maintenance_route_digest
                    AND base.target_generation = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.generation'
                    )
                    AND base.target_generation_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.target_generation_digest'
                    )
                    AND base.promotion_ranking_descriptor_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.ranking_descriptor_digest'
                    )
                    AND base.promotion_checkpoint_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.checkpoint_digest'
                    )
                    AND base.indexed_through_revision = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.indexed_through_revision'
                    )
                    AND base.provider_receipt_digest = json_extract(
                        NEW.authorization_json,
                        '$.base_generation.provider_receipt_digest'
                    )
            )
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection generation or base is invalid');
END;

CREATE TRIGGER relevance_host_projection_no_delete
BEFORE DELETE ON relevance_host_projection_coordination
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection coordination is durable');
END;

CREATE TRIGGER relevance_host_projection_identity_immutable
BEFORE UPDATE OF
    job_id,
    authorization_json,
    authorization_digest,
    operation_route_digest,
    maintenance_route_digest,
    source_authority_id,
    source_corpus_id,
    provider_id,
    provider_plugin_id,
    provider_runtime_artifact_digest,
    target_generation,
    target_generation_digest,
    created_at
ON relevance_host_projection_coordination
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection identity is immutable');
END;

CREATE TRIGGER relevance_host_projection_acquisition_guard
BEFORE UPDATE OF acquisition_generation, last_acquired_at
ON relevance_host_projection_coordination
WHEN NOT (
    OLD.lifecycle_state IN ('active', 'promotion_reserved')
    AND NEW.lifecycle_state = OLD.lifecycle_state
    AND NEW.acquisition_generation = OLD.acquisition_generation + 1
    AND NEW.last_acquired_at IS NOT NULL
    AND NEW.checkpoint_revision = OLD.checkpoint_revision
    AND NEW.target_revision = OLD.target_revision
    AND NEW.target_corpus_revision = OLD.target_corpus_revision
    AND NEW.indexed_through_revision = OLD.indexed_through_revision
    AND NEW.coverage_state = OLD.coverage_state
    AND NEW.settled_operation_id IS OLD.settled_operation_id
    AND NEW.inflight_operation_id IS OLD.inflight_operation_id
    AND NEW.promotion_checkpoint_digest IS OLD.promotion_checkpoint_digest
    AND NEW.promotion_reserved_at IS OLD.promotion_reserved_at
    AND NEW.promoted_at IS OLD.promoted_at
    AND NEW.invalidated_at IS OLD.invalidated_at
    AND EXISTS (
        SELECT 1 FROM jobs
        WHERE jobs.id = OLD.job_id
            AND jobs.job_type = 'relevance.projection.host_local.v1'
            AND jobs.state IN ('queued', 'running')
    )
)
BEGIN
    SELECT RAISE(ABORT, 'invalid host relevance projection acquisition');
END;

CREATE TRIGGER relevance_host_projection_target_guard
BEFORE UPDATE OF target_revision, target_corpus_revision, coverage_state, readiness_state
ON relevance_host_projection_coordination
WHEN NEW.target_revision IS NOT OLD.target_revision
    AND NOT (
        OLD.lifecycle_state = 'active'
        AND NEW.lifecycle_state = OLD.lifecycle_state
        AND NEW.target_revision = OLD.target_revision + 1
        AND NEW.target_corpus_revision > OLD.target_corpus_revision
        AND NEW.checkpoint_revision = OLD.checkpoint_revision
        AND NEW.indexed_through_revision = OLD.indexed_through_revision
        AND NEW.settled_operation_id IS OLD.settled_operation_id
        AND NEW.inflight_operation_id IS OLD.inflight_operation_id
        AND NEW.promotion_checkpoint_digest IS NULL
        AND NEW.promoted_at IS NULL
        AND NEW.invalidated_at IS NULL
        AND EXISTS (
            SELECT 1 FROM jobs
            WHERE jobs.id = OLD.job_id
                AND jobs.job_type = 'relevance.projection.host_local.v1'
                AND jobs.state IN ('queued', 'running')
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'invalid host relevance projection target transition');
END;

CREATE TRIGGER relevance_host_projection_operation_guard
BEFORE UPDATE OF
    inflight_operation_id,
    inflight_operation_kind,
    inflight_opening_acquisition_generation,
    inflight_opening_checkpoint_revision,
    inflight_opening_target_revision,
    inflight_target_generation_digest,
    inflight_base_generation_digest,
    inflight_target_corpus_revision,
    inflight_from_revision,
    inflight_through_revision,
    inflight_batch_digest,
    inflight_opened_at
ON relevance_host_projection_coordination
WHEN NOT (
    (
        OLD.inflight_operation_id IS NULL
        AND NEW.inflight_operation_id IS NOT NULL
        AND OLD.lifecycle_state = 'active'
        AND NEW.lifecycle_state = OLD.lifecycle_state
        AND NEW.acquisition_generation = OLD.acquisition_generation
        AND NEW.checkpoint_revision = OLD.checkpoint_revision
        AND NEW.target_revision = OLD.target_revision
        AND NEW.target_corpus_revision = OLD.target_corpus_revision
        AND NEW.indexed_through_revision = OLD.indexed_through_revision
        AND NEW.settled_operation_id IS OLD.settled_operation_id
        AND NEW.promotion_checkpoint_digest IS NULL
        AND NEW.inflight_opening_acquisition_generation = OLD.acquisition_generation
        AND NEW.inflight_opening_checkpoint_revision = OLD.checkpoint_revision
        AND NEW.inflight_opening_target_revision = OLD.target_revision
        AND EXISTS (
            SELECT 1 FROM jobs
            WHERE jobs.id = OLD.job_id
                AND jobs.job_type = 'relevance.projection.host_local.v1'
                AND jobs.state IN ('queued', 'running')
        )
    )
    OR (
        OLD.inflight_operation_id IS NOT NULL
        AND NEW.inflight_operation_id IS NULL
        AND OLD.lifecycle_state = 'active'
        AND NEW.lifecycle_state = OLD.lifecycle_state
        AND NEW.acquisition_generation = OLD.acquisition_generation
        AND NEW.checkpoint_revision = OLD.checkpoint_revision + 1
        AND NEW.target_revision = OLD.target_revision
        AND NEW.target_corpus_revision = OLD.target_corpus_revision
        AND NEW.settled_operation_id = OLD.inflight_operation_id
        AND NEW.settled_operation_kind = OLD.inflight_operation_kind
        AND NEW.settled_batch_digest IS OLD.inflight_batch_digest
        AND NEW.provider_receipt_digest IS NOT NULL
    )
)
BEGIN
    SELECT RAISE(ABORT, 'invalid host relevance projection operation transition');
END;

CREATE TRIGGER relevance_host_projection_checkpoint_guard
BEFORE UPDATE OF
    checkpoint_revision,
    indexed_through_revision,
    coverage_state,
    settled_operation_id,
    settled_operation_kind,
    settled_batch_digest,
    provider_receipt_digest
ON relevance_host_projection_coordination
WHEN NEW.checkpoint_revision IS NOT OLD.checkpoint_revision
    AND NOT (
        OLD.lifecycle_state = 'active'
        AND NEW.lifecycle_state = OLD.lifecycle_state
        AND OLD.inflight_operation_id IS NOT NULL
        AND NEW.inflight_operation_id IS NULL
        AND NEW.acquisition_generation = OLD.acquisition_generation
        AND NEW.checkpoint_revision = OLD.checkpoint_revision + 1
        AND NEW.target_revision = OLD.target_revision
        AND NEW.target_corpus_revision = OLD.target_corpus_revision
        AND NEW.indexed_through_revision = OLD.inflight_through_revision
        AND NEW.settled_operation_id = OLD.inflight_operation_id
        AND NEW.settled_operation_kind = OLD.inflight_operation_kind
        AND NEW.settled_batch_digest IS OLD.inflight_batch_digest
        AND NEW.provider_receipt_digest IS NOT NULL
        AND (
            (
                OLD.inflight_operation_kind = 'finalize'
                AND NEW.coverage_state = 'partial'
            )
            OR NEW.coverage_state = CASE
                WHEN NEW.indexed_through_revision = NEW.target_corpus_revision
                    THEN 'complete'
                ELSE 'lagging'
            END
        )
        AND EXISTS (
            SELECT 1 FROM jobs
            WHERE jobs.id = OLD.job_id
                AND jobs.job_type = 'relevance.projection.host_local.v1'
                AND jobs.state IN ('queued', 'running')
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'invalid host relevance projection checkpoint transition');
END;

CREATE TRIGGER relevance_host_projection_lifecycle_guard
BEFORE UPDATE OF
    lifecycle_state,
    readiness_state,
    promotion_checkpoint_digest,
    promotion_ranking_descriptor_digest,
    promotion_corpus_revision,
    promotion_reserved_at,
    promoted_at,
    invalidated_at,
    terminal_provider_outcome,
    terminal_provider_outcome_digest
ON relevance_host_projection_coordination
WHEN NEW.lifecycle_state IS NOT OLD.lifecycle_state
    AND NOT (
        (
            OLD.lifecycle_state = 'active'
            AND NEW.lifecycle_state = 'promotion_reserved'
            AND NEW.readiness_state = 'indexing'
            AND NEW.promotion_checkpoint_digest IS NOT NULL
            AND NEW.promotion_ranking_descriptor_digest IS NOT NULL
            AND NEW.promotion_corpus_revision = OLD.target_corpus_revision
            AND NEW.promotion_reserved_at IS NOT NULL
            AND NEW.promoted_at IS NULL
            AND NEW.invalidated_at IS NULL
            AND NEW.terminal_provider_outcome IS OLD.terminal_provider_outcome
            AND NEW.terminal_provider_outcome_digest
                IS OLD.terminal_provider_outcome_digest
            AND OLD.inflight_operation_id IS NULL
            AND OLD.settled_operation_kind = 'finalize'
            AND OLD.coverage_state = 'complete'
            AND OLD.indexed_through_revision = OLD.target_corpus_revision
        )
        OR (
            OLD.lifecycle_state = 'promotion_reserved'
            AND NEW.lifecycle_state = 'promoted'
            AND NEW.readiness_state = 'ready'
            AND NEW.promotion_checkpoint_digest = OLD.promotion_checkpoint_digest
            AND NEW.promotion_ranking_descriptor_digest
                = OLD.promotion_ranking_descriptor_digest
            AND NEW.promotion_corpus_revision = OLD.promotion_corpus_revision
            AND NEW.promotion_reserved_at = OLD.promotion_reserved_at
            AND NEW.promoted_at IS NOT NULL
            AND NEW.invalidated_at IS NULL
            AND NEW.terminal_provider_outcome IS OLD.terminal_provider_outcome
            AND NEW.terminal_provider_outcome_digest
                IS OLD.terminal_provider_outcome_digest
        )
        OR (
            OLD.lifecycle_state IN ('active', 'promotion_reserved', 'promoted')
            AND NEW.lifecycle_state = 'invalidated'
            AND NEW.readiness_state = 'unavailable'
            AND NEW.promotion_checkpoint_digest IS OLD.promotion_checkpoint_digest
            AND NEW.promotion_ranking_descriptor_digest
                IS OLD.promotion_ranking_descriptor_digest
            AND NEW.promotion_corpus_revision IS OLD.promotion_corpus_revision
            AND NEW.promotion_reserved_at IS OLD.promotion_reserved_at
            AND NEW.promoted_at IS OLD.promoted_at
            AND NEW.invalidated_at IS NOT NULL
            AND (
                (
                    NEW.terminal_provider_outcome IS OLD.terminal_provider_outcome
                    AND NEW.terminal_provider_outcome_digest
                        IS OLD.terminal_provider_outcome_digest
                    AND OLD.inflight_operation_id IS NULL
                )
                OR (
                    OLD.lifecycle_state = 'active'
                    AND OLD.inflight_operation_id IS NOT NULL
                    AND OLD.terminal_provider_outcome IS NULL
                    AND OLD.terminal_provider_outcome_digest IS NULL
                    AND NEW.terminal_provider_outcome = 'not_committed'
                    AND NEW.terminal_provider_outcome_digest IS NOT NULL
                )
            )
        )
        OR (
            OLD.lifecycle_state = 'active'
            AND NEW.lifecycle_state = 'outcome_unknown'
            AND NEW.readiness_state = 'unavailable'
            AND NEW.promotion_checkpoint_digest IS OLD.promotion_checkpoint_digest
            AND NEW.promotion_ranking_descriptor_digest
                IS OLD.promotion_ranking_descriptor_digest
            AND NEW.promotion_corpus_revision IS OLD.promotion_corpus_revision
            AND NEW.promotion_reserved_at IS OLD.promotion_reserved_at
            AND NEW.promoted_at IS OLD.promoted_at
            AND NEW.invalidated_at IS NULL
            AND OLD.inflight_operation_id IS NOT NULL
            AND OLD.terminal_provider_outcome IS NULL
            AND OLD.terminal_provider_outcome_digest IS NULL
            AND NEW.terminal_provider_outcome = 'outcome_unknown'
            AND NEW.terminal_provider_outcome_digest IS NOT NULL
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'invalid host relevance projection lifecycle transition');
END;

CREATE TRIGGER relevance_host_projection_lifecycle_only_guard
BEFORE UPDATE OF
    readiness_state,
    promotion_checkpoint_digest,
    promotion_ranking_descriptor_digest,
    promotion_corpus_revision,
    promotion_reserved_at,
    promoted_at,
    invalidated_at,
    terminal_provider_outcome,
    terminal_provider_outcome_digest
ON relevance_host_projection_coordination
WHEN NEW.lifecycle_state = OLD.lifecycle_state
    AND (
        NEW.readiness_state IS NOT OLD.readiness_state
        OR NEW.promotion_checkpoint_digest IS NOT OLD.promotion_checkpoint_digest
        OR NEW.promotion_ranking_descriptor_digest
            IS NOT OLD.promotion_ranking_descriptor_digest
        OR NEW.promotion_corpus_revision IS NOT OLD.promotion_corpus_revision
        OR NEW.promotion_reserved_at IS NOT OLD.promotion_reserved_at
        OR NEW.promoted_at IS NOT OLD.promoted_at
        OR NEW.invalidated_at IS NOT OLD.invalidated_at
        OR NEW.terminal_provider_outcome IS NOT OLD.terminal_provider_outcome
        OR NEW.terminal_provider_outcome_digest
            IS NOT OLD.terminal_provider_outcome_digest
    )
    AND NEW.target_revision = OLD.target_revision
    AND NEW.checkpoint_revision = OLD.checkpoint_revision
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection lifecycle proof is write-once');
END;

CREATE TRIGGER jobs_relevance_host_projection_identity_guard
BEFORE UPDATE OF id, job_type, payload_json ON jobs
WHEN EXISTS (
    SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'authorized host relevance projection Job identity is immutable');
END;

CREATE TRIGGER jobs_relevance_host_projection_terminal_guard
BEFORE UPDATE OF state ON jobs
WHEN (OLD.job_type = 'relevance.projection.host_local.v1'
        OR NEW.job_type = 'relevance.projection.host_local.v1')
    AND NEW.state IN ('completed', 'failed', 'cancelled')
    AND NOT (
        (
            NEW.state = 'completed'
            AND EXISTS (
                SELECT 1
                FROM relevance_host_projection_coordination
                WHERE job_id = OLD.id AND promoted_at IS NOT NULL
            )
        )
        OR (
            NEW.state IN ('failed', 'cancelled')
            AND EXISTS (
                SELECT 1
                FROM relevance_host_projection_coordination
                WHERE job_id = OLD.id AND lifecycle_state = 'invalidated'
            )
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection coordination must terminalize first');
END;

CREATE TRIGGER jobs_relevance_host_projection_terminal_insert_guard
BEFORE INSERT ON jobs
WHEN NEW.job_type = 'relevance.projection.host_local.v1'
    AND NEW.state IN ('completed', 'failed', 'cancelled')
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection Job cannot begin terminal');
END;

-- Mutable, rebuildable projection from the canonical domain-record event ledger.
-- This gives relevance maintenance an O(log n) corpus-revision cursor without
-- OFFSET-scanning every unrelated event in the global ledger.
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision INTEGER NOT NULL PRIMARY KEY CHECK (
        corpus_revision > 0
        AND corpus_revision <= 9007199254740991
    ),
    source_event_sequence INTEGER NOT NULL UNIQUE CHECK (
        source_event_sequence > 0
        AND source_event_sequence <= 9007199254740991
    ) REFERENCES events(sequence)
);

CREATE TRIGGER plugin_domain_record_corpus_events_insert_guard
BEFORE INSERT ON plugin_domain_record_corpus_events
WHEN NOT EXISTS (
    SELECT 1
    FROM events
    WHERE events.sequence = NEW.source_event_sequence
        AND events.source = 'kernel.domain_records'
)
BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping requires its canonical event');
END;

INSERT INTO plugin_domain_record_corpus_events (
    corpus_revision,
    source_event_sequence
)
SELECT
    ROW_NUMBER() OVER (ORDER BY sequence),
    sequence
FROM events
WHERE source = 'kernel.domain_records'
ORDER BY sequence;

-- Turn any pre-existing watermark/ledger disagreement into a migration failure.
INSERT INTO plugin_domain_record_corpus_events (
    corpus_revision,
    source_event_sequence
)
SELECT 0, 0
WHERE EXISTS (
    SELECT 1
    FROM plugin_domain_record_corpus_revision AS watermark
    WHERE watermark.singleton = 1
        AND (
            watermark.revision != (
                SELECT COUNT(*) FROM plugin_domain_record_corpus_events
            )
            OR watermark.latest_event_sequence != COALESCE(
                (
                    SELECT source_event_sequence
                    FROM plugin_domain_record_corpus_events
                    ORDER BY corpus_revision DESC
                    LIMIT 1
                ),
                0
            )
        )
);

CREATE TRIGGER plugin_domain_record_corpus_events_no_update
BEFORE UPDATE ON plugin_domain_record_corpus_events BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping is append-only');
END;

CREATE TRIGGER plugin_domain_record_corpus_events_no_delete
BEFORE DELETE ON plugin_domain_record_corpus_events
BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping is append-only');
END;
