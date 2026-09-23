-- Operator retirement is an additional durable fact, not a rewrite of an
-- uncertain operation. The old coordination row and its proof remain intact.
CREATE TABLE relevance_host_projection_abandonments (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    request_digest TEXT NOT NULL,
    provider_receipt_digest TEXT NOT NULL,
    provider_runtime_artifact_digest TEXT NOT NULL
);

CREATE TRIGGER relevance_projection_abandonment_fact_guard
BEFORE INSERT ON relevance_host_projection_abandonments
WHEN NOT EXISTS (
    SELECT 1 FROM events
    JOIN relevance_host_projection_coordination AS coordination
      ON coordination.job_id = NEW.job_id
    WHERE events.id = NEW.event_id
      AND events.event_type = 'kernel.relevance.projection.abandoned'
      AND events.source = 'kernel.relevance.projection_maintenance'
      AND json_extract(events.payload_json, '$.job_id') = NEW.job_id
      AND json_extract(events.payload_json, '$.authorization_digest') = coordination.authorization_digest
      AND json_extract(events.payload_json, '$.operation_id') = coordination.inflight_operation_id
      AND json_extract(events.payload_json, '$.target_generation_digest') = coordination.target_generation_digest
      AND json_extract(events.payload_json, '$.request_digest') = NEW.request_digest
      AND json_extract(events.payload_json, '$.provider_receipt_digest') = NEW.provider_receipt_digest
      AND json_extract(events.payload_json, '$.provider_runtime_artifact_digest') = NEW.provider_runtime_artifact_digest
      AND coordination.lifecycle_state = 'outcome_unknown'
)
BEGIN
    SELECT RAISE(ABORT, 'index abandonment requires the exact canonical fact');
END;

CREATE TRIGGER relevance_projection_abandonment_immutable
BEFORE UPDATE ON relevance_host_projection_abandonments
BEGIN
    SELECT RAISE(ABORT, 'index abandonment is immutable');
END;

CREATE TRIGGER relevance_projection_abandonment_no_delete
BEFORE DELETE ON relevance_host_projection_abandonments
BEGIN
    SELECT RAISE(ABORT, 'index abandonment is retained');
END;

DROP INDEX relevance_host_projection_one_build_per_source_idx;
CREATE UNIQUE INDEX relevance_host_projection_one_build_per_source_idx
ON relevance_host_projection_coordination (
    source_authority_id,
    source_corpus_id,
    json_extract(authorization_json, '$.source_plugin_id')
)
WHERE lifecycle_state IN ('active', 'promotion_reserved');

CREATE TRIGGER relevance_projection_unretired_source_guard
BEFORE INSERT ON relevance_host_projection_coordination
WHEN EXISTS (
    SELECT 1 FROM relevance_host_projection_coordination AS frozen
    WHERE frozen.lifecycle_state = 'outcome_unknown'
      AND frozen.source_authority_id = NEW.source_authority_id
      AND frozen.source_corpus_id = NEW.source_corpus_id
      AND json_extract(frozen.authorization_json, '$.source_plugin_id')
          = json_extract(NEW.authorization_json, '$.source_plugin_id')
      AND NOT EXISTS (
          SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
          WHERE abandoned.job_id = frozen.job_id
      )
)
BEGIN
    SELECT RAISE(ABORT, 'uncertain index still blocks its source');
END;

-- Retirement terminates the Job, while retaining its uncertain coordination row.
DROP TRIGGER jobs_relevance_host_projection_terminal_guard;
CREATE TRIGGER jobs_relevance_host_projection_terminal_guard
BEFORE UPDATE OF state ON jobs
WHEN (OLD.job_type = 'relevance.projection.host_local.v1'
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
    )
BEGIN
    SELECT RAISE(ABORT, 'host relevance projection coordination must terminalize first');
END;
