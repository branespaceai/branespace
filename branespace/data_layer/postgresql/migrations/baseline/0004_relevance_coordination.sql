CREATE TABLE relevance_query_operations (
    operation_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id) DEFERRABLE INITIALLY DEFERRED,
    operation_nonce TEXT COLLATE "C" NOT NULL UNIQUE,
    operation_kind TEXT COLLATE "C" NOT NULL CHECK (operation_kind IN ('readiness', 'query')),
    runtime_generation TEXT COLLATE "C" NOT NULL,
    route_key_digest TEXT COLLATE "C" NOT NULL CHECK (route_key_digest ~ '^sha256:[0-9a-f]{64}$'),
    operation_route_digest TEXT COLLATE "C" NOT NULL CHECK (operation_route_digest ~ '^sha256:[0-9a-f]{64}$'),
    source_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(source_plugin_id) BETWEEN 1 AND 255),
    authority_id TEXT COLLATE "C" NOT NULL CHECK (length(authority_id) BETWEEN 3 AND 511),
    caller_plugin_id TEXT COLLATE "C" NOT NULL CHECK (length(caller_plugin_id) BETWEEN 1 AND 255),
    purpose_id TEXT COLLATE "C" NOT NULL CHECK (length(purpose_id) BETWEEN 1 AND 255),
    focus_digest TEXT COLLATE "C" NOT NULL CHECK (focus_digest ~ '^sha256:[0-9a-f]{64}$'),
    authority_scope_digest TEXT COLLATE "C" CHECK (authority_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    state TEXT COLLATE "C" NOT NULL CHECK (
        state IN ('prepared', 'in_flight', 'succeeded', 'failed', 'outcome_unknown', 'response_rejected')
    ),
    failure_code TEXT COLLATE "C" CHECK (length(failure_code) BETWEEN 1 AND 255),
    created_at TEXT COLLATE "C" NOT NULL CHECK (length(created_at) > 0),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (length(updated_at) > 0),
    nonce_consumed_at TEXT COLLATE "C" CHECK (length(nonce_consumed_at) > 0),
    terminal_at TEXT COLLATE "C" CHECK (length(terminal_at) > 0),
    focus_session_id TEXT COLLATE "C",
    availability_proven BOOLEAN NOT NULL DEFAULT FALSE CHECK (
        NOT availability_proven OR (state = 'succeeded' AND operation_kind = 'query')
    ),
    provider_plugin_id TEXT COLLATE "C" CHECK (length(provider_plugin_id) BETWEEN 1 AND 255),
    CHECK (operation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (operation_nonce ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (runtime_generation ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
    CHECK (focus_session_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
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
    )
);

CREATE UNIQUE INDEX relevance_query_operations_active_route_idx
    ON relevance_query_operations (route_key_digest) WHERE state IN ('prepared', 'in_flight');

CREATE INDEX relevance_query_operations_runtime_state_idx
    ON relevance_query_operations (runtime_generation, state);

CREATE INDEX events_relevance_query_history_idx
    ON events ((payload_json::jsonb->>'operation_id' COLLATE "C"), sequence)
    WHERE (event_type = 'kernel.relevance.query_operation.recorded' OR source = 'kernel.relevance.query');

CREATE TABLE conversation_relevance_messages (
    message_id TEXT COLLATE "C" PRIMARY KEY,
    conversation_id TEXT COLLATE "C" NOT NULL,
    turn_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    role TEXT COLLATE "C" NOT NULL CHECK (role IN ('user', 'assistant')),
    eligible BOOLEAN NOT NULL,
    source_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    changed_event_sequence BIGINT NOT NULL REFERENCES events(sequence)
);

CREATE INDEX conversation_relevance_messages_focus_idx
    ON conversation_relevance_messages(conversation_id, eligible, message_id);

CREATE TABLE conversation_relevance_changes (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision > 0),
    message_id TEXT COLLATE "C" NOT NULL REFERENCES conversation_relevance_messages(message_id),
    source_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    UNIQUE(message_id, source_event_sequence)
);

CREATE INDEX conversation_relevance_changes_message_idx
    ON conversation_relevance_changes(message_id, corpus_revision DESC);

CREATE FUNCTION record_message_relevance_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Rollback must not leave a gap in the feed. Core's writer owns allocation;
    -- a PostgreSQL sequence would consume values even when its transaction aborts.
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF NOT FOUND THEN RAISE EXCEPTION 'message source writer is unavailable'; END IF;
    INSERT INTO conversation_relevance_changes(corpus_revision, message_id, source_event_sequence)
    SELECT COALESCE(MAX(corpus_revision),0)+1, NEW.message_id, NEW.changed_event_sequence
    FROM conversation_relevance_changes;
    RETURN NEW;
END;
$$;

CREATE TRIGGER conversation_relevance_message_inserted
    AFTER INSERT ON conversation_relevance_messages
    FOR EACH ROW EXECUTE FUNCTION record_message_relevance_change();

CREATE TRIGGER conversation_relevance_eligibility_changed
    AFTER UPDATE OF eligible, changed_event_sequence ON conversation_relevance_messages
    FOR EACH ROW WHEN (NEW.changed_event_sequence != OLD.changed_event_sequence)
    EXECUTE FUNCTION record_message_relevance_change();

CREATE FUNCTION project_message_relevance_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE payload JSONB; target_message TEXT;
BEGIN
    payload := NEW.payload_json::jsonb;
    IF NEW.event_type IN ('kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed') THEN
        INSERT INTO conversation_relevance_messages VALUES (
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted'
                THEN payload->>'submitted_message_id' ELSE payload->>'output_message_id' END,
            payload->>'conversation_id', payload->>'turn_id',
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted'
                THEN payload->>'submitted_content_object_id' ELSE payload->>'output_content_object_id' END,
            CASE WHEN NEW.event_type='kernel.conversation.turn.accepted' THEN 'user' ELSE 'assistant' END,
            COALESCE((SELECT NOT archived FROM conversation_agent_sessions
                WHERE conversation_id=payload->>'conversation_id'), TRUE),
            NEW.sequence, NEW.sequence
        );
    ELSE
        -- Stable key order makes same-event lifecycle changes deterministic.
        FOR target_message IN SELECT message_id FROM conversation_relevance_messages
            WHERE conversation_id=payload->>'session_id' ORDER BY message_id
        LOOP
            UPDATE conversation_relevance_messages
            SET eligible=(NEW.event_type='kernel.conversation.session.restored'),
                changed_event_sequence=NEW.sequence
            WHERE message_id=target_message;
        END LOOP;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER conversation_relevance_event
    AFTER INSERT ON events FOR EACH ROW
    WHEN (NEW.source='kernel.conversation.runtime' AND NEW.event_type IN (
        'kernel.conversation.turn.accepted', 'kernel.conversation.turn.completed',
        'kernel.conversation.session.archived', 'kernel.conversation.session.restored',
        'kernel.conversation.session.deleted'))
    EXECUTE FUNCTION project_message_relevance_event();

CREATE TABLE feedback_assessments (
    assessment_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    actor_id TEXT COLLATE "C" NOT NULL,
    context_authority_id TEXT COLLATE "C" NOT NULL,
    context_brane_id TEXT COLLATE "C" NOT NULL,
    kind TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT COLLATE "C" NOT NULL CHECK (jsonb_typeof(payload_json::jsonb)='object')
);

CREATE INDEX feedback_assessments_context
    ON feedback_assessments(actor_id, context_authority_id, context_brane_id, kind, assessment_id);

CREATE TABLE feedback_command_receipts (
    command_id TEXT COLLATE "C" PRIMARY KEY,
    event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    payload_json TEXT COLLATE "C" NOT NULL CHECK (jsonb_typeof(payload_json::jsonb)='object')
);

CREATE TABLE relevance_host_projection_coordination (
    coordination_sequence BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id TEXT COLLATE "C" NOT NULL PRIMARY KEY
        CHECK (length(trim(job_id)) > 0 AND job_id = trim(job_id))
        REFERENCES jobs(id),
    authorization_json TEXT COLLATE "C" NOT NULL CHECK (
        (authorization_json::jsonb IS NOT NULL)
        AND jsonb_typeof(authorization_json::jsonb) = 'object'
        AND (authorization_json::jsonb #>> '{schema_id}' COLLATE "C")
            = 'relevance.projection.host_local.job_authorization.v1'
        AND (authorization_json::jsonb #>> '{schema_version}')::BIGINT = 1
        AND (authorization_json::jsonb #>> '{job_id}' COLLATE "C") = job_id
        AND (authorization_json::jsonb #>> '{job_type}' COLLATE "C")
            = 'relevance.projection.host_local.v1'
    ),
    authorization_digest TEXT COLLATE "C" NOT NULL UNIQUE CHECK (
        length(authorization_digest) = 71
        AND substr(authorization_digest, 1, 7) = 'sha256:'
        AND substr(authorization_digest, 8) !~ '[^0-9a-f]'
    ),
    operation_route_digest TEXT COLLATE "C" NOT NULL CHECK (
        length(operation_route_digest) = 71
        AND substr(operation_route_digest, 1, 7) = 'sha256:'
        AND substr(operation_route_digest, 8) !~ '[^0-9a-f]'
        AND (authorization_json::jsonb #>> '{operation_route_digest}' COLLATE "C")
            = operation_route_digest
    ),
    maintenance_route_digest TEXT COLLATE "C" NOT NULL CHECK (
        length(maintenance_route_digest) = 71
        AND substr(maintenance_route_digest, 1, 7) = 'sha256:'
        AND substr(maintenance_route_digest, 8) !~ '[^0-9a-f]'
        AND (authorization_json::jsonb #>> '{maintenance_route_digest}' COLLATE "C")
            = maintenance_route_digest
    ),
    source_authority_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(source_authority_id)) > 0
        AND source_authority_id = trim(source_authority_id)
        AND (authorization_json::jsonb #>> '{source_authority_id}' COLLATE "C")
            = source_authority_id
    ),
    source_corpus_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(source_corpus_id)) > 0
        AND source_corpus_id = trim(source_corpus_id)
        AND (authorization_json::jsonb #>> '{source_corpus_id}' COLLATE "C") = source_corpus_id
    ),
    provider_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(provider_id)) > 0
        AND provider_id = trim(provider_id)
        AND (authorization_json::jsonb #>> '{provider_id}' COLLATE "C") = provider_id
    ),
    provider_plugin_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(provider_plugin_id)) > 0
        AND provider_plugin_id = trim(provider_plugin_id)
        AND (authorization_json::jsonb #>> '{provider_plugin_id}' COLLATE "C") = provider_plugin_id
    ),
    provider_runtime_artifact_digest TEXT COLLATE "C" NOT NULL CHECK (
        length(provider_runtime_artifact_digest) = 71
        AND substr(provider_runtime_artifact_digest, 1, 7) = 'sha256:'
        AND substr(provider_runtime_artifact_digest, 8) !~ '[^0-9a-f]'
        AND (authorization_json::jsonb #>> '{provider_runtime_artifact_digest}' COLLATE "C")
            = provider_runtime_artifact_digest
    ),
    embedding_target_digest TEXT COLLATE "C" NOT NULL CHECK (
        length(embedding_target_digest) = 71
        AND substr(embedding_target_digest, 1, 7) = 'sha256:'
        AND substr(embedding_target_digest, 8) !~ '[^0-9a-f]'
        AND (authorization_json::jsonb #>> '{embedding_target_digest}' COLLATE "C")
            = embedding_target_digest
    ),
    embedding_binding_digest TEXT COLLATE "C" NOT NULL CHECK (
        length(embedding_binding_digest) = 71
        AND substr(embedding_binding_digest, 1, 7) = 'sha256:'
        AND substr(embedding_binding_digest, 8) !~ '[^0-9a-f]'
        AND (authorization_json::jsonb #>> '{embedding_binding_digest}' COLLATE "C")
            = embedding_binding_digest
    ),
    target_generation BIGINT NOT NULL CHECK (
        target_generation > 0
        AND target_generation <= 9007199254740991
        AND (authorization_json::jsonb #>> '{target_generation,generation}')::BIGINT
            = target_generation
    ),
    target_generation_digest TEXT COLLATE "C" NOT NULL UNIQUE CHECK (
        length(target_generation_digest) = 71
        AND substr(target_generation_digest, 1, 7) = 'sha256:'
        AND substr(target_generation_digest, 8) !~ '[^0-9a-f]'
    ),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (
        lifecycle_state IN (
            'active', 'promotion_reserved', 'promoted', 'invalidated', 'outcome_unknown'
        )
    ),
    readiness_state TEXT COLLATE "C" NOT NULL CHECK (
        readiness_state IN ('indexing', 'degraded', 'ready', 'unavailable')
    ),
    acquisition_generation BIGINT NOT NULL DEFAULT 0 CHECK (
        acquisition_generation >= 0
        AND acquisition_generation <= 9007199254740991
    ),
    checkpoint_revision BIGINT NOT NULL DEFAULT 0 CHECK (
        checkpoint_revision >= 0
        AND checkpoint_revision <= 9007199254740991
    ),
    target_revision BIGINT NOT NULL DEFAULT 0 CHECK (
        target_revision >= 0
        AND target_revision <= 9007199254740991
    ),
    target_corpus_revision BIGINT NOT NULL CHECK (
        target_corpus_revision >= 0
        AND target_corpus_revision <= 9007199254740991
    ),
    indexed_through_revision BIGINT NOT NULL DEFAULT 0 CHECK (
        indexed_through_revision >= 0
        AND indexed_through_revision <= target_corpus_revision
    ),
    coverage_state TEXT COLLATE "C" NOT NULL CHECK (
        coverage_state IN ('lagging', 'partial', 'complete')
        AND (
            (coverage_state = 'complete' AND indexed_through_revision = target_corpus_revision)
            OR (coverage_state = 'lagging' AND indexed_through_revision < target_corpus_revision)
            OR coverage_state = 'partial'
        )
    ),
    settled_operation_id TEXT COLLATE "C",
    settled_operation_kind TEXT COLLATE "C" CHECK (
        settled_operation_kind IS NULL
        OR settled_operation_kind IN ('seed', 'apply', 'finalize')
    ),
    settled_batch_digest TEXT COLLATE "C" CHECK (
        settled_batch_digest IS NULL
        OR (
            length(settled_batch_digest) = 71
            AND substr(settled_batch_digest, 1, 7) = 'sha256:'
            AND substr(settled_batch_digest, 8) !~ '[^0-9a-f]'
        )
    ),
    provider_receipt_digest TEXT COLLATE "C" CHECK (
        provider_receipt_digest IS NULL
        OR (
            length(provider_receipt_digest) = 71
            AND substr(provider_receipt_digest, 1, 7) = 'sha256:'
            AND substr(provider_receipt_digest, 8) !~ '[^0-9a-f]'
        )
    ),
    terminal_provider_outcome TEXT COLLATE "C" CHECK (
        terminal_provider_outcome IS NULL
        OR terminal_provider_outcome IN ('not_committed', 'outcome_unknown')
    ),
    terminal_provider_outcome_digest TEXT COLLATE "C" CHECK (
        terminal_provider_outcome_digest IS NULL
        OR (
            length(terminal_provider_outcome_digest) = 71
            AND substr(terminal_provider_outcome_digest, 1, 7) = 'sha256:'
            AND substr(terminal_provider_outcome_digest, 8) !~ '[^0-9a-f]'
        )
    ),
    inflight_operation_id TEXT COLLATE "C",
    inflight_operation_kind TEXT COLLATE "C" CHECK (
        inflight_operation_kind IS NULL
        OR inflight_operation_kind IN ('seed', 'apply', 'finalize')
    ),
    inflight_opening_acquisition_generation BIGINT,
    inflight_opening_checkpoint_revision BIGINT,
    inflight_opening_target_revision BIGINT,
    inflight_target_generation_digest TEXT COLLATE "C",
    inflight_base_generation_digest TEXT COLLATE "C",
    inflight_target_corpus_revision BIGINT,
    inflight_from_revision BIGINT,
    inflight_through_revision BIGINT,
    inflight_batch_digest TEXT COLLATE "C",
    inflight_opened_at TEXT COLLATE "C",
    promotion_checkpoint_digest TEXT COLLATE "C",
    promotion_ranking_descriptor_digest TEXT COLLATE "C",
    promotion_corpus_revision BIGINT,
    created_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(created_at)) > 0 AND created_at = trim(created_at)
    ),
    updated_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(updated_at)) > 0 AND updated_at = trim(updated_at)
    ),
    last_acquired_at TEXT COLLATE "C" CHECK (
        last_acquired_at IS NULL
        OR (length(trim(last_acquired_at)) > 0 AND last_acquired_at = trim(last_acquired_at))
    ),
    promotion_reserved_at TEXT COLLATE "C" CHECK (
        promotion_reserved_at IS NULL
        OR (
            length(trim(promotion_reserved_at)) > 0
            AND promotion_reserved_at = trim(promotion_reserved_at)
        )
    ),
    promoted_at TEXT COLLATE "C" CHECK (
        promoted_at IS NULL
        OR (length(trim(promoted_at)) > 0 AND promoted_at = trim(promoted_at))
    ),
    invalidated_at TEXT COLLATE "C" CHECK (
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
            AND inflight_base_generation_digest IS NOT DISTINCT FROM (authorization_json::jsonb #>> '{base_generation_digest}' COLLATE "C")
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

CREATE TABLE relevance_host_projection_abandonments (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES jobs(id),
    event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id),
    request_digest TEXT COLLATE "C" NOT NULL,
    provider_receipt_digest TEXT COLLATE "C" NOT NULL,
    provider_runtime_artifact_digest TEXT COLLATE "C" NOT NULL
);

CREATE UNIQUE INDEX relevance_host_projection_one_build_per_source_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    (authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
)
WHERE lifecycle_state IN ('active', 'promotion_reserved');

CREATE UNIQUE INDEX relevance_host_projection_one_promoted_per_source_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    (authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C")
)
WHERE lifecycle_state = 'promoted';

CREATE INDEX relevance_host_projection_recovery_idx
ON relevance_host_projection_coordination (
    lifecycle_state,
    last_acquired_at,
    created_at,
    job_id
);

CREATE UNIQUE INDEX relevance_host_projection_source_provider_generation_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    (authorization_json::jsonb #>> '{source_plugin_id}' COLLATE "C"),
    provider_plugin_id,
    provider_id,
    target_generation
);
