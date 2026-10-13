-- Native acquisition, checkpoint, lifecycle, Job and immutable-fact guards.
CREATE TRIGGER jobs_relevance_projection_identity_guard
BEFORE UPDATE ON jobs
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('ID') OR UPDATING('JOB_TYPE') OR UPDATING('PAYLOAD_JSON')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = :OLD.id )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'authorized host relevance projection Job identity is immutable'); END IF;
END;
/
CREATE TRIGGER jobs_relevance_projection_terminal_guard
BEFORE UPDATE OF state ON jobs
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT (((DBMS_LOB.COMPARE(:OLD.job_type, 'relevance.projection.host_local.v1' )=0 OR
        DBMS_LOB.COMPARE(:NEW.job_type, 'relevance.projection.host_local.v1' )=0) AND :NEW.state IN ( 'completed' ,
        'failed' , 'cancelled' ) AND NOT ( (:NEW.state = 'completed' AND EXISTS ( SELECT 1 FROM
        relevance_host_projection_coordination WHERE job_id = :OLD.id AND promoted_at IS NOT NULL )) OR (:NEW.state
        IN ( 'failed' , 'cancelled' ) AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE
        job_id = :OLD.id AND lifecycle_state = 'invalidated' )) OR (:NEW.state = 'failed' AND EXISTS ( SELECT 1
        FROM relevance_host_projection_abandonments WHERE job_id = :OLD.id )) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'host relevance projection coordination must terminalize first'); END IF;
END;
/
CREATE TRIGGER jobs_relevance_projection_terminal_insert_guard
BEFORE INSERT ON jobs
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((DBMS_LOB.COMPARE(:NEW.job_type, 'relevance.projection.host_local.v1' )=0 AND :NEW.state IN (
        'completed' , 'failed' , 'cancelled' )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'host relevance projection Job cannot begin terminal'); END IF;
END;
/
CREATE TRIGGER relevance_projection_acquisition_guard
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('ACQUISITION_GENERATION') OR UPDATING('LAST_ACQUIRED_AT')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ( :OLD.lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND :NEW.lifecycle_state =
        :OLD.lifecycle_state AND :NEW.acquisition_generation = :OLD.acquisition_generation + 1 AND
        :NEW.last_acquired_at IS NOT NULL AND :NEW.checkpoint_revision = :OLD.checkpoint_revision AND
        :NEW.target_revision = :OLD.target_revision AND :NEW.target_corpus_revision = :OLD.target_corpus_revision
        AND :NEW.indexed_through_revision = :OLD.indexed_through_revision AND :NEW.coverage_state =
        :OLD.coverage_state AND ((:NEW.settled_operation_id IS NOT NULL AND :OLD.settled_operation_id IS NOT NULL
        AND DBMS_LOB.COMPARE(:NEW.settled_operation_id,:OLD.settled_operation_id)=0) OR (:NEW.settled_operation_id
        IS NULL AND :OLD.settled_operation_id IS NULL)) AND ((:NEW.inflight_operation_id IS NOT NULL AND
        :OLD.inflight_operation_id IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.inflight_operation_id,:OLD.inflight_operation_id)=0) OR (:NEW.inflight_operation_id
        IS NULL AND :OLD.inflight_operation_id IS NULL)) AND ((:NEW.promotion_checkpoint_digest IS NOT NULL AND
        :OLD.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promotion_checkpoint_digest=:OLD.promotion_checkpoint_digest) OR (:NEW.promotion_checkpoint_digest IS
        NULL AND :OLD.promotion_checkpoint_digest IS NULL)) AND ((:NEW.promotion_reserved_at IS NOT NULL AND
        :OLD.promotion_reserved_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,:OLD.promotion_reserved_at)=0) OR (:NEW.promotion_reserved_at
        IS NULL AND :OLD.promotion_reserved_at IS NULL)) AND ((:NEW.promoted_at IS NOT NULL AND :OLD.promoted_at IS
        NOT NULL AND DBMS_LOB.COMPARE(:NEW.promoted_at,:OLD.promoted_at)=0) OR (:NEW.promoted_at IS NULL AND
        :OLD.promoted_at IS NULL)) AND ((:NEW.invalidated_at IS NOT NULL AND :OLD.invalidated_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.invalidated_at,:OLD.invalidated_at)=0) OR (:NEW.invalidated_at IS NULL AND
        :OLD.invalidated_at IS NULL)) AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = :OLD.job_id AND
        DBMS_LOB.COMPARE(jobs.job_type, 'relevance.projection.host_local.v1' )=0 AND jobs.state IN ( 'queued' ,
        'running' ) ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'invalid host relevance projection acquisition'); END IF;
END;
/
CREATE TRIGGER relevance_projection_checkpoint_guard
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('CHECKPOINT_REVISION') OR UPDATING('INDEXED_THROUGH_REVISION') OR UPDATING('COVERAGE_STATE') OR UPDATING('SETTLED_OPERATION_ID') OR UPDATING('SETTLED_OPERATION_KIND') OR UPDATING('SETTLED_BATCH_DIGEST') OR UPDATING('PROVIDER_RECEIPT_DIGEST')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((:NEW.checkpoint_revision IS NOT NULL AND :OLD.checkpoint_revision IS NOT NULL AND
        :NEW.checkpoint_revision=:OLD.checkpoint_revision) OR (:NEW.checkpoint_revision IS NULL AND
        :OLD.checkpoint_revision IS NULL)) AND NOT ( :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state =
        :OLD.lifecycle_state AND :OLD.inflight_operation_id IS NOT NULL AND :NEW.inflight_operation_id IS NULL AND
        :NEW.acquisition_generation = :OLD.acquisition_generation AND :NEW.checkpoint_revision =
        :OLD.checkpoint_revision + 1 AND :NEW.target_revision = :OLD.target_revision AND
        :NEW.target_corpus_revision = :OLD.target_corpus_revision AND :NEW.indexed_through_revision =
        :OLD.inflight_through_revision AND DBMS_LOB.COMPARE(:NEW.settled_operation_id,:OLD.inflight_operation_id)=0
        AND :NEW.settled_operation_kind = :OLD.inflight_operation_kind AND ((:NEW.settled_batch_digest IS NOT NULL
        AND :OLD.inflight_batch_digest IS NOT NULL AND :NEW.settled_batch_digest=:OLD.inflight_batch_digest) OR
        (:NEW.settled_batch_digest IS NULL AND :OLD.inflight_batch_digest IS NULL)) AND
        :NEW.provider_receipt_digest IS NOT NULL AND ( ( :OLD.inflight_operation_kind = 'finalize' AND
        :NEW.coverage_state = 'partial' ) OR :NEW.coverage_state = CASE WHEN :NEW.indexed_through_revision =
        :NEW.target_corpus_revision THEN 'complete' ELSE 'lagging' END ) AND EXISTS ( SELECT 1 FROM jobs WHERE
        jobs.id = :OLD.job_id AND DBMS_LOB.COMPARE(jobs.job_type, 'relevance.projection.host_local.v1' )=0 AND
        jobs.state IN ( 'queued' , 'running' ) ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'invalid host relevance projection checkpoint transition'); END IF;
END;
/
CREATE TRIGGER relevance_projection_identity_immutable
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('COORDINATION_SEQUENCE') OR UPDATING('JOB_ID') OR UPDATING('AUTHORIZATION_JSON') OR UPDATING('AUTHORIZATION_DIGEST') OR UPDATING('OPERATION_ROUTE_DIGEST') OR UPDATING('MAINTENANCE_ROUTE_DIGEST') OR UPDATING('SOURCE_AUTHORITY_ID') OR UPDATING('SOURCE_CORPUS_ID') OR UPDATING('PROVIDER_ID') OR UPDATING('PROVIDER_PLUGIN_ID') OR UPDATING('PROVIDER_RUNTIME_ARTIFACT_DIGEST') OR UPDATING('TARGET_GENERATION') OR UPDATING('TARGET_GENERATION_DIGEST') OR UPDATING('CREATED_AT')) THEN RETURN; END IF;
    RAISE_APPLICATION_ERROR(-20030,'host relevance projection identity is immutable');
END;
/
CREATE TRIGGER relevance_projection_insert_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((:NEW.lifecycle_state != 'active' OR :NEW.readiness_state != 'indexing' OR :NEW.acquisition_generation
        != 0 OR :NEW.checkpoint_revision != 0 OR :NEW.target_revision != 0 OR :NEW.indexed_through_revision != 0 OR
        :NEW.coverage_state != CASE WHEN :NEW.target_corpus_revision = 0 THEN 'complete' ELSE 'lagging' END OR
        :NEW.settled_operation_id IS NOT NULL OR :NEW.inflight_operation_id IS NOT NULL OR
        :NEW.terminal_provider_outcome IS NOT NULL OR :NEW.terminal_provider_outcome_digest IS NOT NULL OR
        :NEW.promotion_checkpoint_digest IS NOT NULL OR :NEW.last_acquired_at IS NOT NULL OR
        :NEW.promotion_reserved_at IS NOT NULL OR :NEW.promoted_at IS NOT NULL OR :NEW.invalidated_at IS NOT NULL
        OR NOT ((:NEW.created_at IS NOT NULL AND :NEW.updated_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.created_at,:NEW.updated_at)=0) OR (:NEW.created_at IS NULL AND :NEW.updated_at IS
        NULL))));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'host relevance projection must begin active'); END IF;
END;
/
CREATE TRIGGER relevance_projection_insert_job_guard
BEFORE INSERT ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT (((SELECT COUNT(*) FROM JSON_TABLE(:NEW.authorization_json, '$.*' COLUMNS (member_number FOR
        ORDINALITY))) != 24 OR NOT EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = :NEW.job_id AND
        DBMS_LOB.COMPARE(jobs.job_type, 'relevance.projection.host_local.v1' )=0 AND jobs.state IN ( 'queued' ,
        'running' ) AND (jobs.payload_json IS JSON STRICT) AND JSON_VALUE(jobs.payload_json, '$.type()' RETURNING
        VARCHAR2(16)) = 'object' AND (SELECT COUNT(*) FROM JSON_TABLE(jobs.payload_json, '$.*' COLUMNS
        (member_number FOR ORDINALITY))) = 24 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.schema_id.stringOnly()' RETURNING CLOB), 'relevance.projection.host_local.job_metadata.v1' )=0 AND
        JSON_VALUE(jobs.payload_json, '$.schema_version.numberOnly()' RETURNING NUMBER) = 1 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.job_type.stringOnly()' RETURNING CLOB),
        'relevance.projection.host_local.v1' )=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.operation_route_digest.stringOnly()' RETURNING CLOB),:NEW.operation_route_digest)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.maintenance_route_digest.stringOnly()' RETURNING
        CLOB),:NEW.maintenance_route_digest)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.source_authority_id.stringOnly()' RETURNING CLOB),:NEW.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.source_corpus_id.stringOnly()' RETURNING
        CLOB),:NEW.source_corpus_id)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.privacy_scope_digest.stringOnly()' RETURNING CLOB),JSON_VALUE(:NEW.authorization_json,
        '$.privacy_scope_digest.stringOnly()' RETURNING CLOB))=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.tenant_scope_digest.stringOnly()' RETURNING CLOB),JSON_VALUE(:NEW.authorization_json,
        '$.tenant_scope_digest.stringOnly()' RETURNING CLOB))=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.source_plugin_id.stringOnly()' RETURNING CLOB),JSON_VALUE(:NEW.authorization_json,
        '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND JSON_EQUAL(JSON_QUERY(jobs.payload_json,
        '$.facet_set' RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json, '$.facet_set' RETURNING CLOB
        WITH WRAPPER)) AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.provider_id.stringOnly()' RETURNING
        CLOB),:NEW.provider_id)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.provider_plugin_id.stringOnly()' RETURNING CLOB),:NEW.provider_plugin_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.provider_runtime_artifact_digest.stringOnly()' RETURNING
        CLOB),:NEW.provider_runtime_artifact_digest)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json,
        '$.embedding_target_digest.stringOnly()' RETURNING CLOB),:NEW.embedding_target_digest)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.embedding_binding_digest.stringOnly()' RETURNING
        CLOB),:NEW.embedding_binding_digest)=0 AND JSON_EQUAL(JSON_QUERY(jobs.payload_json, '$.target_generation'
        RETURNING CLOB WITH WRAPPER),JSON_QUERY(:NEW.authorization_json, '$.target_generation' RETURNING CLOB WITH
        WRAPPER)) AND ((JSON_QUERY(jobs.payload_json, '$.base_generation' RETURNING CLOB WITH WRAPPER) IS NOT NULL
        AND JSON_QUERY(:NEW.authorization_json, '$.base_generation' RETURNING CLOB WITH WRAPPER) IS NOT NULL AND
        JSON_EQUAL(JSON_QUERY(jobs.payload_json, '$.base_generation' RETURNING CLOB WITH
        WRAPPER),JSON_QUERY(:NEW.authorization_json, '$.base_generation' RETURNING CLOB WITH WRAPPER))) OR
        (JSON_QUERY(jobs.payload_json, '$.base_generation' RETURNING CLOB WITH WRAPPER) IS NULL AND
        JSON_QUERY(:NEW.authorization_json, '$.base_generation' RETURNING CLOB WITH WRAPPER) IS NULL)) AND
        ((JSON_VALUE(jobs.payload_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS NOT NULL AND
        JSON_VALUE(:NEW.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS NOT NULL AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.base_generation_digest.stringOnly()' RETURNING
        CLOB),JSON_VALUE(:NEW.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB))=0) OR
        (JSON_VALUE(jobs.payload_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS NULL AND
        JSON_VALUE(:NEW.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS NULL)) AND
        JSON_EQUAL(JSON_QUERY(jobs.payload_json, '$.ranking_descriptor' RETURNING CLOB WITH
        WRAPPER),JSON_QUERY(:NEW.authorization_json, '$.ranking_descriptor' RETURNING CLOB WITH WRAPPER)) AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.maintenance_authority_scope_schema_id.stringOnly()'
        RETURNING CLOB), 'relevance.projection.host_local.maintenance_authority_scope.v1' )=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(jobs.payload_json, '$.maintenance_authority_scope_digest.stringOnly()'
        RETURNING CLOB),JSON_VALUE(:NEW.authorization_json, '$.maintenance_authority_scope_digest.stringOnly()'
        RETURNING CLOB))=0 AND JSON_EQUAL(JSON_QUERY(jobs.payload_json, '$.payload_persisted' RETURNING CLOB WITH
        WRAPPER), '[false]' ) AND JSON_EQUAL(JSON_QUERY(jobs.payload_json, '$.response_data_persisted' RETURNING
        CLOB WITH WRAPPER), '[false]' ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'host relevance projection requires its exact live Job'); END IF;
END;
/
CREATE TRIGGER relevance_projection_lifecycle_guard
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('LIFECYCLE_STATE') OR UPDATING('READINESS_STATE') OR UPDATING('PROMOTION_CHECKPOINT_DIGEST') OR UPDATING('PROMOTION_RANKING_DESCRIPTOR_DIGEST') OR UPDATING('PROMOTION_CORPUS_REVISION') OR UPDATING('PROMOTION_RESERVED_AT') OR UPDATING('PROMOTED_AT') OR UPDATING('INVALIDATED_AT') OR UPDATING('TERMINAL_PROVIDER_OUTCOME') OR UPDATING('TERMINAL_PROVIDER_OUTCOME_DIGEST')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((:NEW.lifecycle_state IS NOT NULL AND :OLD.lifecycle_state IS NOT NULL AND
        :NEW.lifecycle_state=:OLD.lifecycle_state) OR (:NEW.lifecycle_state IS NULL AND :OLD.lifecycle_state IS
        NULL)) AND NOT ( ( :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state = 'promotion_reserved' AND
        :NEW.readiness_state = 'indexing' AND :NEW.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promotion_ranking_descriptor_digest IS NOT NULL AND :NEW.promotion_corpus_revision =
        :OLD.target_corpus_revision AND :NEW.promotion_reserved_at IS NOT NULL AND :NEW.promoted_at IS NULL AND
        :NEW.invalidated_at IS NULL AND ((:NEW.terminal_provider_outcome IS NOT NULL AND
        :OLD.terminal_provider_outcome IS NOT NULL AND
        :NEW.terminal_provider_outcome=:OLD.terminal_provider_outcome) OR (:NEW.terminal_provider_outcome IS NULL
        AND :OLD.terminal_provider_outcome IS NULL)) AND ((:NEW.terminal_provider_outcome_digest IS NOT NULL AND
        :OLD.terminal_provider_outcome_digest IS NOT NULL AND
        :NEW.terminal_provider_outcome_digest=:OLD.terminal_provider_outcome_digest) OR
        (:NEW.terminal_provider_outcome_digest IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL)) AND
        :OLD.inflight_operation_id IS NULL AND :OLD.settled_operation_kind = 'finalize' AND :OLD.coverage_state =
        'complete' AND :OLD.indexed_through_revision = :OLD.target_corpus_revision ) OR ( :OLD.lifecycle_state =
        'promotion_reserved' AND :NEW.lifecycle_state = 'promoted' AND :NEW.readiness_state = 'ready' AND
        :NEW.promotion_checkpoint_digest = :OLD.promotion_checkpoint_digest AND
        :NEW.promotion_ranking_descriptor_digest = :OLD.promotion_ranking_descriptor_digest AND
        :NEW.promotion_corpus_revision = :OLD.promotion_corpus_revision AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,:OLD.promotion_reserved_at)=0 AND :NEW.promoted_at IS NOT NULL
        AND :NEW.invalidated_at IS NULL AND ((:NEW.terminal_provider_outcome IS NOT NULL AND
        :OLD.terminal_provider_outcome IS NOT NULL AND
        :NEW.terminal_provider_outcome=:OLD.terminal_provider_outcome) OR (:NEW.terminal_provider_outcome IS NULL
        AND :OLD.terminal_provider_outcome IS NULL)) AND ((:NEW.terminal_provider_outcome_digest IS NOT NULL AND
        :OLD.terminal_provider_outcome_digest IS NOT NULL AND
        :NEW.terminal_provider_outcome_digest=:OLD.terminal_provider_outcome_digest) OR
        (:NEW.terminal_provider_outcome_digest IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL)) ) OR (
        :OLD.lifecycle_state IN ( 'active' , 'promotion_reserved' , 'promoted' ) AND :NEW.lifecycle_state =
        'invalidated' AND :NEW.readiness_state = 'unavailable' AND ((:NEW.promotion_checkpoint_digest IS NOT NULL
        AND :OLD.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promotion_checkpoint_digest=:OLD.promotion_checkpoint_digest) OR (:NEW.promotion_checkpoint_digest IS
        NULL AND :OLD.promotion_checkpoint_digest IS NULL)) AND ((:NEW.promotion_ranking_descriptor_digest IS NOT
        NULL AND :OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        :NEW.promotion_ranking_descriptor_digest=:OLD.promotion_ranking_descriptor_digest) OR
        (:NEW.promotion_ranking_descriptor_digest IS NULL AND :OLD.promotion_ranking_descriptor_digest IS NULL))
        AND ((:NEW.promotion_corpus_revision IS NOT NULL AND :OLD.promotion_corpus_revision IS NOT NULL AND
        :NEW.promotion_corpus_revision=:OLD.promotion_corpus_revision) OR (:NEW.promotion_corpus_revision IS NULL
        AND :OLD.promotion_corpus_revision IS NULL)) AND ((:NEW.promotion_reserved_at IS NOT NULL AND
        :OLD.promotion_reserved_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,:OLD.promotion_reserved_at)=0) OR (:NEW.promotion_reserved_at
        IS NULL AND :OLD.promotion_reserved_at IS NULL)) AND ((:NEW.promoted_at IS NOT NULL AND :OLD.promoted_at IS
        NOT NULL AND DBMS_LOB.COMPARE(:NEW.promoted_at,:OLD.promoted_at)=0) OR (:NEW.promoted_at IS NULL AND
        :OLD.promoted_at IS NULL)) AND :NEW.invalidated_at IS NOT NULL AND ( ( ((:NEW.terminal_provider_outcome IS
        NOT NULL AND :OLD.terminal_provider_outcome IS NOT NULL AND
        :NEW.terminal_provider_outcome=:OLD.terminal_provider_outcome) OR (:NEW.terminal_provider_outcome IS NULL
        AND :OLD.terminal_provider_outcome IS NULL)) AND ((:NEW.terminal_provider_outcome_digest IS NOT NULL AND
        :OLD.terminal_provider_outcome_digest IS NOT NULL AND
        :NEW.terminal_provider_outcome_digest=:OLD.terminal_provider_outcome_digest) OR
        (:NEW.terminal_provider_outcome_digest IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL)) AND
        :OLD.inflight_operation_id IS NULL ) OR ( :OLD.lifecycle_state = 'active' AND :OLD.inflight_operation_id IS
        NOT NULL AND :OLD.terminal_provider_outcome IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL AND
        :NEW.terminal_provider_outcome = 'not_committed' AND :NEW.terminal_provider_outcome_digest IS NOT NULL ) )
        ) OR ( :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state = 'outcome_unknown' AND
        :NEW.readiness_state = 'unavailable' AND ((:NEW.promotion_checkpoint_digest IS NOT NULL AND
        :OLD.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promotion_checkpoint_digest=:OLD.promotion_checkpoint_digest) OR (:NEW.promotion_checkpoint_digest IS
        NULL AND :OLD.promotion_checkpoint_digest IS NULL)) AND ((:NEW.promotion_ranking_descriptor_digest IS NOT
        NULL AND :OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        :NEW.promotion_ranking_descriptor_digest=:OLD.promotion_ranking_descriptor_digest) OR
        (:NEW.promotion_ranking_descriptor_digest IS NULL AND :OLD.promotion_ranking_descriptor_digest IS NULL))
        AND ((:NEW.promotion_corpus_revision IS NOT NULL AND :OLD.promotion_corpus_revision IS NOT NULL AND
        :NEW.promotion_corpus_revision=:OLD.promotion_corpus_revision) OR (:NEW.promotion_corpus_revision IS NULL
        AND :OLD.promotion_corpus_revision IS NULL)) AND ((:NEW.promotion_reserved_at IS NOT NULL AND
        :OLD.promotion_reserved_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,:OLD.promotion_reserved_at)=0) OR (:NEW.promotion_reserved_at
        IS NULL AND :OLD.promotion_reserved_at IS NULL)) AND ((:NEW.promoted_at IS NOT NULL AND :OLD.promoted_at IS
        NOT NULL AND DBMS_LOB.COMPARE(:NEW.promoted_at,:OLD.promoted_at)=0) OR (:NEW.promoted_at IS NULL AND
        :OLD.promoted_at IS NULL)) AND :NEW.invalidated_at IS NULL AND :OLD.inflight_operation_id IS NOT NULL AND
        :OLD.terminal_provider_outcome IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL AND
        :NEW.terminal_provider_outcome = 'outcome_unknown' AND :NEW.terminal_provider_outcome_digest IS NOT NULL )
        )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'invalid host relevance projection lifecycle transition'); END IF;
END;
/
CREATE TRIGGER relevance_projection_lifecycle_only_guard
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('READINESS_STATE') OR UPDATING('PROMOTION_CHECKPOINT_DIGEST') OR UPDATING('PROMOTION_RANKING_DESCRIPTOR_DIGEST') OR UPDATING('PROMOTION_CORPUS_REVISION') OR UPDATING('PROMOTION_RESERVED_AT') OR UPDATING('PROMOTED_AT') OR UPDATING('INVALIDATED_AT') OR UPDATING('TERMINAL_PROVIDER_OUTCOME') OR UPDATING('TERMINAL_PROVIDER_OUTCOME_DIGEST')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((:NEW.lifecycle_state = :OLD.lifecycle_state AND ( NOT ((:NEW.readiness_state IS NOT NULL AND
        :OLD.readiness_state IS NOT NULL AND :NEW.readiness_state=:OLD.readiness_state) OR (:NEW.readiness_state IS
        NULL AND :OLD.readiness_state IS NULL)) OR NOT ((:NEW.promotion_checkpoint_digest IS NOT NULL AND
        :OLD.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promotion_checkpoint_digest=:OLD.promotion_checkpoint_digest) OR (:NEW.promotion_checkpoint_digest IS
        NULL AND :OLD.promotion_checkpoint_digest IS NULL)) OR NOT ((:NEW.promotion_ranking_descriptor_digest IS
        NOT NULL AND :OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        :NEW.promotion_ranking_descriptor_digest=:OLD.promotion_ranking_descriptor_digest) OR
        (:NEW.promotion_ranking_descriptor_digest IS NULL AND :OLD.promotion_ranking_descriptor_digest IS NULL)) OR
        NOT ((:NEW.promotion_corpus_revision IS NOT NULL AND :OLD.promotion_corpus_revision IS NOT NULL AND
        :NEW.promotion_corpus_revision=:OLD.promotion_corpus_revision) OR (:NEW.promotion_corpus_revision IS NULL
        AND :OLD.promotion_corpus_revision IS NULL)) OR NOT ((:NEW.promotion_reserved_at IS NOT NULL AND
        :OLD.promotion_reserved_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,:OLD.promotion_reserved_at)=0) OR (:NEW.promotion_reserved_at
        IS NULL AND :OLD.promotion_reserved_at IS NULL)) OR NOT ((:NEW.promoted_at IS NOT NULL AND :OLD.promoted_at
        IS NOT NULL AND DBMS_LOB.COMPARE(:NEW.promoted_at,:OLD.promoted_at)=0) OR (:NEW.promoted_at IS NULL AND
        :OLD.promoted_at IS NULL)) OR NOT ((:NEW.invalidated_at IS NOT NULL AND :OLD.invalidated_at IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.invalidated_at,:OLD.invalidated_at)=0) OR (:NEW.invalidated_at IS NULL AND
        :OLD.invalidated_at IS NULL)) OR NOT ((:NEW.terminal_provider_outcome IS NOT NULL AND
        :OLD.terminal_provider_outcome IS NOT NULL AND
        :NEW.terminal_provider_outcome=:OLD.terminal_provider_outcome) OR (:NEW.terminal_provider_outcome IS NULL
        AND :OLD.terminal_provider_outcome IS NULL)) OR NOT ((:NEW.terminal_provider_outcome_digest IS NOT NULL AND
        :OLD.terminal_provider_outcome_digest IS NOT NULL AND
        :NEW.terminal_provider_outcome_digest=:OLD.terminal_provider_outcome_digest) OR
        (:NEW.terminal_provider_outcome_digest IS NULL AND :OLD.terminal_provider_outcome_digest IS NULL)) ) AND
        :NEW.target_revision = :OLD.target_revision AND :NEW.checkpoint_revision = :OLD.checkpoint_revision));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'host relevance projection lifecycle proof is write-once'); END IF;
END;
/
CREATE TRIGGER relevance_projection_no_delete
BEFORE DELETE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    RAISE_APPLICATION_ERROR(-20030,'host relevance projection coordination is durable');
END;
/
CREATE TRIGGER relevance_projection_operation_guard
BEFORE UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF UPDATING AND NOT (UPDATING('INFLIGHT_OPERATION_ID') OR UPDATING('INFLIGHT_OPERATION_KIND') OR UPDATING('INFLIGHT_OPENING_ACQUISITION_GENERATION') OR UPDATING('INFLIGHT_OPENING_CHECKPOINT_REVISION') OR UPDATING('INFLIGHT_OPENING_TARGET_REVISION') OR UPDATING('INFLIGHT_TARGET_GENERATION_DIGEST') OR UPDATING('INFLIGHT_BASE_GENERATION_DIGEST') OR UPDATING('INFLIGHT_TARGET_CORPUS_REVISION') OR UPDATING('INFLIGHT_FROM_REVISION') OR UPDATING('INFLIGHT_THROUGH_REVISION') OR UPDATING('INFLIGHT_BATCH_DIGEST') OR UPDATING('INFLIGHT_OPENED_AT')) THEN RETURN; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ( ( :OLD.inflight_operation_id IS NULL AND :NEW.inflight_operation_id IS NOT NULL AND
        :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state = :OLD.lifecycle_state AND
        :NEW.acquisition_generation = :OLD.acquisition_generation AND :NEW.checkpoint_revision =
        :OLD.checkpoint_revision AND :NEW.target_revision = :OLD.target_revision AND :NEW.target_corpus_revision =
        :OLD.target_corpus_revision AND :NEW.indexed_through_revision = :OLD.indexed_through_revision AND
        ((:NEW.settled_operation_id IS NOT NULL AND :OLD.settled_operation_id IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.settled_operation_id,:OLD.settled_operation_id)=0) OR (:NEW.settled_operation_id IS
        NULL AND :OLD.settled_operation_id IS NULL)) AND :NEW.promotion_checkpoint_digest IS NULL AND
        :NEW.inflight_opening_acquisition_generation = :OLD.acquisition_generation AND
        :NEW.inflight_opening_checkpoint_revision = :OLD.checkpoint_revision AND
        :NEW.inflight_opening_target_revision = :OLD.target_revision AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id
        = :OLD.job_id AND DBMS_LOB.COMPARE(jobs.job_type, 'relevance.projection.host_local.v1' )=0 AND jobs.state
        IN ( 'queued' , 'running' ) ) ) OR ( :OLD.inflight_operation_id IS NOT NULL AND :NEW.inflight_operation_id
        IS NULL AND :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state = :OLD.lifecycle_state AND
        :NEW.acquisition_generation = :OLD.acquisition_generation AND :NEW.checkpoint_revision =
        :OLD.checkpoint_revision + 1 AND :NEW.target_revision = :OLD.target_revision AND
        :NEW.target_corpus_revision = :OLD.target_corpus_revision AND
        DBMS_LOB.COMPARE(:NEW.settled_operation_id,:OLD.inflight_operation_id)=0 AND :NEW.settled_operation_kind =
        :OLD.inflight_operation_kind AND ((:NEW.settled_batch_digest IS NOT NULL AND :OLD.inflight_batch_digest IS
        NOT NULL AND :NEW.settled_batch_digest=:OLD.inflight_batch_digest) OR (:NEW.settled_batch_digest IS NULL
        AND :OLD.inflight_batch_digest IS NULL)) AND :NEW.provider_receipt_digest IS NOT NULL ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'invalid host relevance projection operation transition'); END IF;
END;
/
CREATE TRIGGER relevance_projection_target_guard
BEFORE UPDATE OF target_revision, target_corpus_revision, coverage_state, readiness_state ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((:NEW.target_revision IS NOT NULL AND :OLD.target_revision IS NOT NULL AND
        :NEW.target_revision=:OLD.target_revision) OR (:NEW.target_revision IS NULL AND :OLD.target_revision IS
        NULL)) AND NOT ( :OLD.lifecycle_state = 'active' AND :NEW.lifecycle_state = :OLD.lifecycle_state AND
        :NEW.target_revision = :OLD.target_revision + 1 AND :NEW.target_corpus_revision >
        :OLD.target_corpus_revision AND :NEW.checkpoint_revision = :OLD.checkpoint_revision AND
        :NEW.indexed_through_revision = :OLD.indexed_through_revision AND ((:NEW.settled_operation_id IS NOT NULL
        AND :OLD.settled_operation_id IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.settled_operation_id,:OLD.settled_operation_id)=0) OR (:NEW.settled_operation_id IS
        NULL AND :OLD.settled_operation_id IS NULL)) AND ((:NEW.inflight_operation_id IS NOT NULL AND
        :OLD.inflight_operation_id IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.inflight_operation_id,:OLD.inflight_operation_id)=0) OR (:NEW.inflight_operation_id
        IS NULL AND :OLD.inflight_operation_id IS NULL)) AND :NEW.promotion_checkpoint_digest IS NULL AND
        :NEW.promoted_at IS NULL AND :NEW.invalidated_at IS NULL AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id =
        :OLD.job_id AND DBMS_LOB.COMPARE(jobs.job_type, 'relevance.projection.host_local.v1' )=0 AND jobs.state IN
        ( 'queued' , 'running' ) ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'invalid host relevance projection target transition'); END IF;
END;
/
CREATE TRIGGER relevance_projection_abandonment_fact_guard
BEFORE INSERT ON relevance_host_projection_abandonments
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT EXISTS ( SELECT 1 FROM events JOIN relevance_host_projection_coordination coordination ON
        coordination.job_id = :NEW.job_id WHERE events.id = :NEW.event_id AND events.event_type =
        'kernel.relevance.projection.abandoned' AND events.source = 'kernel.relevance.projection_maintenance' AND
        DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json, '$.job_id.stringOnly()' RETURNING CLOB),:NEW.job_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json, '$.authorization_digest.stringOnly()' RETURNING
        CLOB),coordination.authorization_digest)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json,
        '$.operation_id.stringOnly()' RETURNING CLOB),coordination.inflight_operation_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json, '$.target_generation_digest.stringOnly()' RETURNING
        CLOB),coordination.target_generation_digest)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json,
        '$.request_digest.stringOnly()' RETURNING CLOB),:NEW.request_digest)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json, '$.provider_receipt_digest.stringOnly()' RETURNING
        CLOB),:NEW.provider_receipt_digest)=0 AND DBMS_LOB.COMPARE(JSON_VALUE(events.payload_json,
        '$.provider_runtime_artifact_digest.stringOnly()' RETURNING CLOB),:NEW.provider_runtime_artifact_digest)=0
        AND coordination.lifecycle_state = 'outcome_unknown' )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'index abandonment requires the exact canonical fact'); END IF;
END;
/
CREATE TRIGGER relevance_projection_abandonment_immutable
BEFORE UPDATE ON relevance_host_projection_abandonments
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    RAISE_APPLICATION_ERROR(-20030,'index abandonment is immutable');
END;
/
CREATE TRIGGER relevance_projection_abandonment_no_delete
BEFORE DELETE ON relevance_host_projection_abandonments
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    RAISE_APPLICATION_ERROR(-20030,'index abandonment is retained');
END;
/
