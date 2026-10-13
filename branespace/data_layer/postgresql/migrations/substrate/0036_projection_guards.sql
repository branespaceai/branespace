-- Native transition guards preserve exact Jobs, generations and uncertain effects.

CREATE FUNCTION jobs_relevance_host_projection_identity_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (EXISTS (
    SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = OLD.id
)) THEN
        RAISE EXCEPTION 'authorized host relevance projection Job identity is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jobs_relevance_host_projection_identity_guard
BEFORE UPDATE OF id, job_type, payload_json ON jobs
FOR EACH ROW EXECUTE FUNCTION jobs_relevance_host_projection_identity_guard_fn();

CREATE FUNCTION jobs_relevance_host_projection_terminal_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ((OLD.job_type = 'relevance.projection.host_local.v1'
        OR NEW.job_type = 'relevance.projection.host_local.v1')
    AND NEW.state IN ('completed', 'failed', 'cancelled')
    AND NOT (
        (NEW.state = 'completed' AND EXISTS (
            SELECT 1 FROM relevance_host_projection_coordination
            WHERE job_id = OLD.id AND promoted_at IS NOT NULL
        ))
        OR (NEW.state IN ('failed', 'cancelled') AND EXISTS (
            SELECT 1 FROM relevance_host_projection_coordination
            WHERE job_id = OLD.id AND lifecycle_state = 'invalidated'
        ))
        OR (NEW.state = 'failed' AND EXISTS (
            SELECT 1 FROM relevance_host_projection_abandonments
            WHERE job_id = OLD.id
        ))
    )) THEN
        RAISE EXCEPTION 'host relevance projection coordination must terminalize first' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jobs_relevance_host_projection_terminal_guard
BEFORE UPDATE OF state ON jobs
FOR EACH ROW EXECUTE FUNCTION jobs_relevance_host_projection_terminal_guard_fn();

CREATE FUNCTION jobs_relevance_host_projection_terminal_insert_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.job_type = 'relevance.projection.host_local.v1'
    AND NEW.state IN ('completed', 'failed', 'cancelled')) THEN
        RAISE EXCEPTION 'host relevance projection Job cannot begin terminal' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jobs_relevance_host_projection_terminal_insert_guard
BEFORE INSERT ON jobs
FOR EACH ROW EXECUTE FUNCTION jobs_relevance_host_projection_terminal_insert_guard_fn();

CREATE FUNCTION relevance_host_projection_acquisition_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NOT (
    OLD.lifecycle_state IN ('active', 'promotion_reserved')
    AND NEW.lifecycle_state = OLD.lifecycle_state
    AND NEW.acquisition_generation = OLD.acquisition_generation + 1
    AND NEW.last_acquired_at IS NOT NULL
    AND NEW.checkpoint_revision = OLD.checkpoint_revision
    AND NEW.target_revision = OLD.target_revision
    AND NEW.target_corpus_revision = OLD.target_corpus_revision
    AND NEW.indexed_through_revision = OLD.indexed_through_revision
    AND NEW.coverage_state = OLD.coverage_state
    AND NEW.settled_operation_id IS NOT DISTINCT FROM OLD.settled_operation_id
    AND NEW.inflight_operation_id IS NOT DISTINCT FROM OLD.inflight_operation_id
    AND NEW.promotion_checkpoint_digest IS NOT DISTINCT FROM OLD.promotion_checkpoint_digest
    AND NEW.promotion_reserved_at IS NOT DISTINCT FROM OLD.promotion_reserved_at
    AND NEW.promoted_at IS NOT DISTINCT FROM OLD.promoted_at
    AND NEW.invalidated_at IS NOT DISTINCT FROM OLD.invalidated_at
    AND EXISTS (
        SELECT 1 FROM jobs
        WHERE jobs.id = OLD.job_id
            AND jobs.job_type = 'relevance.projection.host_local.v1'
            AND jobs.state IN ('queued', 'running')
    )
)) THEN
        RAISE EXCEPTION 'invalid host relevance projection acquisition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_acquisition_guard
BEFORE UPDATE OF acquisition_generation, last_acquired_at ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_acquisition_guard_fn();

CREATE FUNCTION relevance_host_projection_checkpoint_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.checkpoint_revision IS DISTINCT FROM OLD.checkpoint_revision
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
        AND NEW.settled_batch_digest IS NOT DISTINCT FROM OLD.inflight_batch_digest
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
    )) THEN
        RAISE EXCEPTION 'invalid host relevance projection checkpoint transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_checkpoint_guard
BEFORE UPDATE OF
    checkpoint_revision,
    indexed_through_revision,
    coverage_state,
    settled_operation_id,
    settled_operation_kind,
    settled_batch_digest,
    provider_receipt_digest ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_checkpoint_guard_fn();

CREATE FUNCTION relevance_host_projection_identity_immutable_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
        RAISE EXCEPTION 'host relevance projection identity is immutable' USING ERRCODE = '23514';
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_identity_immutable
BEFORE UPDATE OF coordination_sequence,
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
    created_at ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_identity_immutable_fn();

CREATE FUNCTION relevance_host_projection_insert_generation_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (EXISTS (
        SELECT 1
        FROM relevance_host_projection_coordination AS prior
        WHERE prior.source_authority_id = NEW.source_authority_id
            AND prior.source_corpus_id = NEW.source_corpus_id
            AND (prior.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
                = (NEW.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
            AND prior.provider_id = NEW.provider_id
            AND prior.provider_plugin_id = NEW.provider_plugin_id
            AND prior.target_generation >= NEW.target_generation
    )
    OR NOT (
        (
            jsonb_typeof(NEW.authorization_json::jsonb #> '{base_generation}') = 'null'
            AND jsonb_typeof(NEW.authorization_json::jsonb #> '{base_generation_digest}') = 'null'
            AND jsonb_typeof(NEW.authorization_json::jsonb #> '{target_generation,base_generation_digest}') = 'null'
        )
        OR (
            jsonb_typeof(NEW.authorization_json::jsonb #> '{base_generation}') = 'object'
            AND (
                SELECT COUNT(*)
                FROM jsonb_object_keys(NEW.authorization_json::jsonb #> '{base_generation}')
            ) = 11
            AND jsonb_typeof(NEW.authorization_json::jsonb #> '{base_generation_digest}') = 'string'
            AND (NEW.authorization_json::jsonb #>> '{target_generation,base_generation_digest}' COLLATE "C") = (NEW.authorization_json::jsonb #>> '{base_generation_digest}' COLLATE "C")
            AND (NEW.authorization_json::jsonb #>> '{base_generation,projection_space_digest}' COLLATE "C") = (NEW.authorization_json::jsonb #>> '{target_generation,projection_space_digest}' COLLATE "C")
            AND (NEW.authorization_json::jsonb #>> '{base_generation,generation}')::BIGINT
                < NEW.target_generation
            AND (NEW.authorization_json::jsonb #>> '{base_generation,indexed_through_revision}')::BIGINT <= NEW.target_corpus_revision
            AND EXISTS (
                SELECT 1
                FROM relevance_host_projection_coordination AS base
                WHERE base.job_id = (NEW.authorization_json::jsonb #>> '{base_generation,job_id}' COLLATE "C")
                    AND base.lifecycle_state = 'promoted'
                    AND base.readiness_state = 'ready'
                    AND base.coverage_state = 'complete'
                    AND base.inflight_operation_id IS NULL
                    AND base.source_authority_id = NEW.source_authority_id
                    AND base.source_corpus_id = NEW.source_corpus_id
                    AND (base.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
                        = (NEW.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
                    AND base.provider_id = NEW.provider_id
                    AND base.provider_plugin_id = NEW.provider_plugin_id
                    AND (base.authorization_json::jsonb #> '{facet_set}')
                        = (NEW.authorization_json::jsonb #> '{facet_set}')
                    AND base.maintenance_route_digest = (NEW.authorization_json::jsonb #>> '{base_generation,maintenance_route_digest}' COLLATE "C")
                    AND (base.authorization_json::jsonb #>> '{target_generation,projection_space_digest}' COLLATE "C") = (NEW.authorization_json::jsonb #>> '{base_generation,projection_space_digest}' COLLATE "C")
                    AND NOT EXISTS (
                        SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                        WHERE abandoned.job_id = base.job_id
                    )
                    AND base.target_generation = (NEW.authorization_json::jsonb #>> '{base_generation,generation}')::BIGINT
                    AND base.target_generation_digest = (NEW.authorization_json::jsonb #>> '{base_generation,target_generation_digest}' COLLATE "C")
                    AND base.promotion_ranking_descriptor_digest = (NEW.authorization_json::jsonb #>> '{base_generation,ranking_descriptor_digest}' COLLATE "C")
                    AND base.promotion_checkpoint_digest = (NEW.authorization_json::jsonb #>> '{base_generation,checkpoint_digest}' COLLATE "C")
                    AND base.indexed_through_revision = (NEW.authorization_json::jsonb #>> '{base_generation,indexed_through_revision}')::BIGINT
                    AND base.provider_receipt_digest = (NEW.authorization_json::jsonb #>> '{base_generation,provider_receipt_digest}' COLLATE "C")
            )
        )
    )) THEN
        RAISE EXCEPTION 'host relevance projection generation or base is invalid' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_insert_generation_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_insert_generation_guard_fn();

CREATE FUNCTION relevance_host_projection_insert_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.lifecycle_state != 'active'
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
    OR NEW.created_at IS DISTINCT FROM NEW.updated_at) THEN
        RAISE EXCEPTION 'host relevance projection must begin active' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_insert_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_insert_guard_fn();

CREATE FUNCTION relevance_host_projection_insert_job_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ((SELECT COUNT(*) FROM jsonb_object_keys(NEW.authorization_json::jsonb)) != 24
    OR NOT EXISTS (
        SELECT 1
        FROM jobs
        WHERE jobs.id = NEW.job_id
            AND jobs.job_type = 'relevance.projection.host_local.v1'
            AND jobs.state IN ('queued', 'running')
            AND (jobs.payload_json::jsonb IS NOT NULL)
            AND jsonb_typeof(jobs.payload_json::jsonb) = 'object'
            AND (SELECT COUNT(*) FROM jsonb_object_keys(jobs.payload_json::jsonb)) = 24
            AND (jobs.payload_json::jsonb #>> '{schema_id}' COLLATE "C")
                = 'relevance.projection.host_local.job_metadata.v1'
            AND (jobs.payload_json::jsonb #>> '{schema_version}')::BIGINT = 1
            AND (jobs.payload_json::jsonb #>> '{job_type}' COLLATE "C")
                = 'relevance.projection.host_local.v1'
            AND (jobs.payload_json::jsonb #>> '{operation_route_digest}' COLLATE "C")
                = NEW.operation_route_digest
            AND (jobs.payload_json::jsonb #>> '{maintenance_route_digest}' COLLATE "C")
                = NEW.maintenance_route_digest
            AND (jobs.payload_json::jsonb #>> '{source_authority_id}' COLLATE "C")
                = NEW.source_authority_id
            AND (jobs.payload_json::jsonb #>> '{source_corpus_id}' COLLATE "C")
                = NEW.source_corpus_id
            AND (jobs.payload_json::jsonb #>> '{privacy_scope_digest}' COLLATE "C")
                = (NEW.authorization_json::jsonb #>> '{privacy_scope_digest}' COLLATE "C")
            AND (jobs.payload_json::jsonb #>> '{tenant_scope_digest}' COLLATE "C")
                = (NEW.authorization_json::jsonb #>> '{tenant_scope_digest}' COLLATE "C")
            AND (jobs.payload_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
                = (NEW.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
            AND (jobs.payload_json::jsonb #> '{facet_set}')
                = (NEW.authorization_json::jsonb #> '{facet_set}')
            AND (jobs.payload_json::jsonb #>> '{provider_id}' COLLATE "C") = NEW.provider_id
            AND (jobs.payload_json::jsonb #>> '{provider_plugin_id}' COLLATE "C")
                = NEW.provider_plugin_id
            AND (jobs.payload_json::jsonb #>> '{provider_runtime_artifact_digest}' COLLATE "C")
                = NEW.provider_runtime_artifact_digest
            AND (jobs.payload_json::jsonb #>> '{embedding_target_digest}' COLLATE "C")
                = NEW.embedding_target_digest
            AND (jobs.payload_json::jsonb #>> '{embedding_binding_digest}' COLLATE "C")
                = NEW.embedding_binding_digest
            AND (jobs.payload_json::jsonb #> '{target_generation}')
                = (NEW.authorization_json::jsonb #> '{target_generation}')
            AND (jobs.payload_json::jsonb #> '{base_generation}')
                IS NOT DISTINCT FROM (NEW.authorization_json::jsonb #> '{base_generation}')
            AND (jobs.payload_json::jsonb #>> '{base_generation_digest}' COLLATE "C")
                IS NOT DISTINCT FROM (NEW.authorization_json::jsonb #>> '{base_generation_digest}' COLLATE "C")
            AND (jobs.payload_json::jsonb #> '{ranking_descriptor}')
                = (NEW.authorization_json::jsonb #> '{ranking_descriptor}')
            AND (jobs.payload_json::jsonb #>> '{maintenance_authority_scope_schema_id}' COLLATE "C")
                = 'relevance.projection.host_local.maintenance_authority_scope.v1'
            AND (jobs.payload_json::jsonb #>> '{maintenance_authority_scope_digest}' COLLATE "C")
                = (NEW.authorization_json::jsonb #>> '{maintenance_authority_scope_digest}' COLLATE "C")
            AND (jobs.payload_json::jsonb #> '{payload_persisted}') = 'false'::jsonb
            AND (jobs.payload_json::jsonb #> '{response_data_persisted}') = 'false'::jsonb
    )) THEN
        RAISE EXCEPTION 'host relevance projection requires its exact live Job' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_insert_job_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_insert_job_guard_fn();

CREATE FUNCTION relevance_host_projection_lifecycle_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.lifecycle_state IS DISTINCT FROM OLD.lifecycle_state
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
            AND NEW.terminal_provider_outcome IS NOT DISTINCT FROM OLD.terminal_provider_outcome
            AND NEW.terminal_provider_outcome_digest
                IS NOT DISTINCT FROM OLD.terminal_provider_outcome_digest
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
            AND NEW.terminal_provider_outcome IS NOT DISTINCT FROM OLD.terminal_provider_outcome
            AND NEW.terminal_provider_outcome_digest
                IS NOT DISTINCT FROM OLD.terminal_provider_outcome_digest
        )
        OR (
            OLD.lifecycle_state IN ('active', 'promotion_reserved', 'promoted')
            AND NEW.lifecycle_state = 'invalidated'
            AND NEW.readiness_state = 'unavailable'
            AND NEW.promotion_checkpoint_digest IS NOT DISTINCT FROM OLD.promotion_checkpoint_digest
            AND NEW.promotion_ranking_descriptor_digest
                IS NOT DISTINCT FROM OLD.promotion_ranking_descriptor_digest
            AND NEW.promotion_corpus_revision IS NOT DISTINCT FROM OLD.promotion_corpus_revision
            AND NEW.promotion_reserved_at IS NOT DISTINCT FROM OLD.promotion_reserved_at
            AND NEW.promoted_at IS NOT DISTINCT FROM OLD.promoted_at
            AND NEW.invalidated_at IS NOT NULL
            AND (
                (
                    NEW.terminal_provider_outcome IS NOT DISTINCT FROM OLD.terminal_provider_outcome
                    AND NEW.terminal_provider_outcome_digest
                        IS NOT DISTINCT FROM OLD.terminal_provider_outcome_digest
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
            AND NEW.promotion_checkpoint_digest IS NOT DISTINCT FROM OLD.promotion_checkpoint_digest
            AND NEW.promotion_ranking_descriptor_digest
                IS NOT DISTINCT FROM OLD.promotion_ranking_descriptor_digest
            AND NEW.promotion_corpus_revision IS NOT DISTINCT FROM OLD.promotion_corpus_revision
            AND NEW.promotion_reserved_at IS NOT DISTINCT FROM OLD.promotion_reserved_at
            AND NEW.promoted_at IS NOT DISTINCT FROM OLD.promoted_at
            AND NEW.invalidated_at IS NULL
            AND OLD.inflight_operation_id IS NOT NULL
            AND OLD.terminal_provider_outcome IS NULL
            AND OLD.terminal_provider_outcome_digest IS NULL
            AND NEW.terminal_provider_outcome = 'outcome_unknown'
            AND NEW.terminal_provider_outcome_digest IS NOT NULL
        )
    )) THEN
        RAISE EXCEPTION 'invalid host relevance projection lifecycle transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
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
    terminal_provider_outcome_digest ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_lifecycle_guard_fn();

CREATE FUNCTION relevance_host_projection_lifecycle_only_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.lifecycle_state = OLD.lifecycle_state
    AND (
        NEW.readiness_state IS DISTINCT FROM OLD.readiness_state
        OR NEW.promotion_checkpoint_digest IS DISTINCT FROM OLD.promotion_checkpoint_digest
        OR NEW.promotion_ranking_descriptor_digest
            IS DISTINCT FROM OLD.promotion_ranking_descriptor_digest
        OR NEW.promotion_corpus_revision IS DISTINCT FROM OLD.promotion_corpus_revision
        OR NEW.promotion_reserved_at IS DISTINCT FROM OLD.promotion_reserved_at
        OR NEW.promoted_at IS DISTINCT FROM OLD.promoted_at
        OR NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at
        OR NEW.terminal_provider_outcome IS DISTINCT FROM OLD.terminal_provider_outcome
        OR NEW.terminal_provider_outcome_digest
            IS DISTINCT FROM OLD.terminal_provider_outcome_digest
    )
    AND NEW.target_revision = OLD.target_revision
    AND NEW.checkpoint_revision = OLD.checkpoint_revision) THEN
        RAISE EXCEPTION 'host relevance projection lifecycle proof is write-once' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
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
    terminal_provider_outcome_digest ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_lifecycle_only_guard_fn();

CREATE FUNCTION relevance_host_projection_no_delete_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
        RAISE EXCEPTION 'host relevance projection coordination is durable' USING ERRCODE = '23514';
    RETURN OLD;
END;
$$;
CREATE TRIGGER relevance_host_projection_no_delete
BEFORE DELETE ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_no_delete_fn();

CREATE FUNCTION relevance_host_projection_operation_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NOT (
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
        AND NEW.settled_operation_id IS NOT DISTINCT FROM OLD.settled_operation_id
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
        AND NEW.settled_batch_digest IS NOT DISTINCT FROM OLD.inflight_batch_digest
        AND NEW.provider_receipt_digest IS NOT NULL
    )
)) THEN
        RAISE EXCEPTION 'invalid host relevance projection operation transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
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
    inflight_opened_at ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_operation_guard_fn();

CREATE FUNCTION relevance_host_projection_target_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.target_revision IS DISTINCT FROM OLD.target_revision
    AND NOT (
        OLD.lifecycle_state = 'active'
        AND NEW.lifecycle_state = OLD.lifecycle_state
        AND NEW.target_revision = OLD.target_revision + 1
        AND NEW.target_corpus_revision > OLD.target_corpus_revision
        AND NEW.checkpoint_revision = OLD.checkpoint_revision
        AND NEW.indexed_through_revision = OLD.indexed_through_revision
        AND NEW.settled_operation_id IS NOT DISTINCT FROM OLD.settled_operation_id
        AND NEW.inflight_operation_id IS NOT DISTINCT FROM OLD.inflight_operation_id
        AND NEW.promotion_checkpoint_digest IS NULL
        AND NEW.promoted_at IS NULL
        AND NEW.invalidated_at IS NULL
        AND EXISTS (
            SELECT 1 FROM jobs
            WHERE jobs.id = OLD.job_id
                AND jobs.job_type = 'relevance.projection.host_local.v1'
                AND jobs.state IN ('queued', 'running')
        )
    )) THEN
        RAISE EXCEPTION 'invalid host relevance projection target transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_host_projection_target_guard
BEFORE UPDATE OF target_revision, target_corpus_revision, coverage_state, readiness_state ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_host_projection_target_guard_fn();

CREATE FUNCTION relevance_projection_abandonment_fact_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NOT EXISTS (
    SELECT 1 FROM events
    JOIN relevance_host_projection_coordination AS coordination
      ON coordination.job_id = NEW.job_id
    WHERE events.id = NEW.event_id
      AND events.event_type = 'kernel.relevance.projection.abandoned'
      AND events.source = 'kernel.relevance.projection_maintenance'
      AND (events.payload_json::jsonb #>> '{job_id}' COLLATE "C") = NEW.job_id
      AND (events.payload_json::jsonb #>> '{authorization_digest}' COLLATE "C") = coordination.authorization_digest
      AND (events.payload_json::jsonb #>> '{operation_id}' COLLATE "C") = coordination.inflight_operation_id
      AND (events.payload_json::jsonb #>> '{target_generation_digest}' COLLATE "C") = coordination.target_generation_digest
      AND (events.payload_json::jsonb #>> '{request_digest}' COLLATE "C") = NEW.request_digest
      AND (events.payload_json::jsonb #>> '{provider_receipt_digest}' COLLATE "C") = NEW.provider_receipt_digest
      AND (events.payload_json::jsonb #>> '{provider_runtime_artifact_digest}' COLLATE "C") = NEW.provider_runtime_artifact_digest
      AND coordination.lifecycle_state = 'outcome_unknown'
)) THEN
        RAISE EXCEPTION 'index abandonment requires the exact canonical fact' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_projection_abandonment_fact_guard
BEFORE INSERT ON relevance_host_projection_abandonments
FOR EACH ROW EXECUTE FUNCTION relevance_projection_abandonment_fact_guard_fn();

CREATE FUNCTION relevance_projection_abandonment_immutable_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
        RAISE EXCEPTION 'index abandonment is immutable' USING ERRCODE = '23514';
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_projection_abandonment_immutable
BEFORE UPDATE ON relevance_host_projection_abandonments
FOR EACH ROW EXECUTE FUNCTION relevance_projection_abandonment_immutable_fn();

CREATE FUNCTION relevance_projection_abandonment_no_delete_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
        RAISE EXCEPTION 'index abandonment is retained' USING ERRCODE = '23514';
    RETURN OLD;
END;
$$;
CREATE TRIGGER relevance_projection_abandonment_no_delete
BEFORE DELETE ON relevance_host_projection_abandonments
FOR EACH ROW EXECUTE FUNCTION relevance_projection_abandonment_no_delete_fn();

CREATE FUNCTION relevance_projection_unretired_source_guard_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (EXISTS (
    SELECT 1 FROM relevance_host_projection_coordination AS frozen
    WHERE frozen.lifecycle_state = 'outcome_unknown'
      AND frozen.source_authority_id = NEW.source_authority_id
      AND frozen.source_corpus_id = NEW.source_corpus_id
      AND (frozen.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
          = (NEW.authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
      AND NOT EXISTS (
          SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
          WHERE abandoned.job_id = frozen.job_id
      )
)) THEN
        RAISE EXCEPTION 'uncertain index still blocks its source' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_projection_unretired_source_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW EXECUTE FUNCTION relevance_projection_unretired_source_guard_fn();
