-- Native Core-owned projection coordination; provider index payload stays private.
CREATE TABLE relevance_host_projection_coordination (
    coordination_sequence NUMBER(19) GENERATED ALWAYS AS IDENTITY UNIQUE,
    job_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES jobs(id),
    authorization_json CLOB NOT NULL CHECK (authorization_json IS JSON STRICT WITH UNIQUE KEYS),
    authorization_digest VARCHAR2(71 BYTE) NOT NULL UNIQUE,
    operation_route_digest VARCHAR2(71 BYTE) NOT NULL,
    maintenance_route_digest VARCHAR2(71 BYTE) NOT NULL,
    source_authority_id CLOB NOT NULL,
    source_corpus_id CLOB NOT NULL,
    provider_id CLOB NOT NULL,
    provider_plugin_id CLOB NOT NULL,
    provider_runtime_artifact_digest VARCHAR2(71 BYTE) NOT NULL,
    embedding_target_digest VARCHAR2(71 BYTE) NOT NULL,
    embedding_binding_digest VARCHAR2(71 BYTE) NOT NULL,
    target_generation NUMBER(19) NOT NULL,
    target_generation_digest VARCHAR2(71 BYTE) NOT NULL UNIQUE,
    lifecycle_state VARCHAR2(32 BYTE) NOT NULL,
    readiness_state VARCHAR2(32 BYTE) NOT NULL,
    acquisition_generation NUMBER(19) DEFAULT 0 NOT NULL,
    checkpoint_revision NUMBER(19) DEFAULT 0 NOT NULL,
    target_revision NUMBER(19) DEFAULT 0 NOT NULL,
    target_corpus_revision NUMBER(19) NOT NULL,
    indexed_through_revision NUMBER(19) DEFAULT 0 NOT NULL,
    coverage_state VARCHAR2(32 BYTE) NOT NULL,
    settled_operation_id CLOB,
    settled_operation_kind VARCHAR2(32 BYTE),
    settled_batch_digest VARCHAR2(71 BYTE),
    provider_receipt_digest VARCHAR2(71 BYTE),
    terminal_provider_outcome VARCHAR2(32 BYTE),
    terminal_provider_outcome_digest VARCHAR2(71 BYTE),
    inflight_operation_id CLOB,
    inflight_operation_kind VARCHAR2(32 BYTE),
    inflight_opening_acquisition_generation NUMBER(19),
    inflight_opening_checkpoint_revision NUMBER(19),
    inflight_opening_target_revision NUMBER(19),
    inflight_target_generation_digest VARCHAR2(71 BYTE),
    inflight_base_generation_digest VARCHAR2(71 BYTE),
    inflight_target_corpus_revision NUMBER(19),
    inflight_from_revision NUMBER(19),
    inflight_through_revision NUMBER(19),
    inflight_batch_digest VARCHAR2(71 BYTE),
    inflight_opened_at CLOB,
    promotion_checkpoint_digest VARCHAR2(71 BYTE),
    promotion_ranking_descriptor_digest VARCHAR2(71 BYTE),
    promotion_corpus_revision NUMBER(19),
    created_at CLOB NOT NULL,
    updated_at CLOB NOT NULL,
    last_acquired_at CLOB,
    promotion_reserved_at CLOB,
    promoted_at CLOB,
    invalidated_at CLOB
)
/
CREATE TABLE relevance_host_projection_abandonments (
    job_id VARCHAR2(36 BYTE) PRIMARY KEY REFERENCES jobs(id),
    event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    request_digest VARCHAR2(71 BYTE) NOT NULL,
    provider_receipt_digest VARCHAR2(71 BYTE) NOT NULL,
    provider_runtime_artifact_digest VARCHAR2(71 BYTE) NOT NULL
)
/
CREATE INDEX relevance_projection_recovery ON relevance_host_projection_coordination(lifecycle_state,job_id)
/
CREATE TRIGGER relevance_projection_shape
BEFORE INSERT OR UPDATE ON relevance_host_projection_coordination
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (length(TRIM(:NEW.job_id)) > 0 AND :NEW.job_id = TRIM(:NEW.job_id)) AND ((:NEW.authorization_json IS JSON
        STRICT) AND JSON_VALUE(:NEW.authorization_json, '$.type()' RETURNING VARCHAR2(16)) = 'object' AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.schema_id.stringOnly()' RETURNING CLOB),
        'relevance.projection.host_local.job_authorization.v1' )=0 AND JSON_VALUE(:NEW.authorization_json,
        '$.schema_version.numberOnly()' RETURNING NUMBER) = 1 AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.job_id.stringOnly()' RETURNING CLOB),:NEW.job_id)=0
        AND DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.job_type.stringOnly()' RETURNING CLOB),
        'relevance.projection.host_local.v1' )=0) AND (length(:NEW.authorization_digest) = 71 AND
        substr(:NEW.authorization_digest, 1, 7) = 'sha256:' AND NOT REGEXP_LIKE(substr(:NEW.authorization_digest,
        8), '[^0-9a-f]' , 'c' )) AND (length(:NEW.operation_route_digest) = 71 AND
        substr(:NEW.operation_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.operation_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.operation_route_digest.stringOnly()' RETURNING
        CLOB),:NEW.operation_route_digest)=0) AND (length(:NEW.maintenance_route_digest) = 71 AND
        substr(:NEW.maintenance_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.maintenance_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.maintenance_route_digest.stringOnly()' RETURNING
        CLOB),:NEW.maintenance_route_digest)=0) AND (length(TRIM(:NEW.source_authority_id)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.source_authority_id,TRIM(:NEW.source_authority_id))=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.source_authority_id.stringOnly()' RETURNING
        CLOB),:NEW.source_authority_id)=0) AND (length(TRIM(:NEW.source_corpus_id)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.source_corpus_id,TRIM(:NEW.source_corpus_id))=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.source_corpus_id.stringOnly()' RETURNING
        CLOB),:NEW.source_corpus_id)=0) AND (length(TRIM(:NEW.provider_id)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.provider_id,TRIM(:NEW.provider_id))=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.provider_id.stringOnly()' RETURNING
        CLOB),:NEW.provider_id)=0) AND (length(TRIM(:NEW.provider_plugin_id)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.provider_plugin_id,TRIM(:NEW.provider_plugin_id))=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.provider_plugin_id.stringOnly()' RETURNING
        CLOB),:NEW.provider_plugin_id)=0) AND (length(:NEW.provider_runtime_artifact_digest) = 71 AND
        substr(:NEW.provider_runtime_artifact_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.provider_runtime_artifact_digest, 8), '[^0-9a-f]' , 'c' ) AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.provider_runtime_artifact_digest.stringOnly()'
        RETURNING CLOB),:NEW.provider_runtime_artifact_digest)=0) AND (length(:NEW.embedding_target_digest) = 71
        AND substr(:NEW.embedding_target_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.embedding_target_digest, 8), '[^0-9a-f]' , 'c' ) AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.embedding_target_digest.stringOnly()' RETURNING
        CLOB),:NEW.embedding_target_digest)=0) AND (length(:NEW.embedding_binding_digest) = 71 AND
        substr(:NEW.embedding_binding_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.embedding_binding_digest, 8), '[^0-9a-f]' , 'c' ) AND
        DBMS_LOB.COMPARE(JSON_VALUE(:NEW.authorization_json, '$.embedding_binding_digest.stringOnly()' RETURNING
        CLOB),:NEW.embedding_binding_digest)=0) AND (:NEW.target_generation > 0 AND :NEW.target_generation <=
        9007199254740991 AND JSON_VALUE(:NEW.authorization_json, '$.target_generation.generation.numberOnly()'
        RETURNING NUMBER) = :NEW.target_generation) AND (length(:NEW.target_generation_digest) = 71 AND
        substr(:NEW.target_generation_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.target_generation_digest, 8), '[^0-9a-f]' , 'c' )) AND (:NEW.lifecycle_state IN (
        'active' , 'promotion_reserved' , 'promoted' , 'invalidated' , 'outcome_unknown' )) AND
        (:NEW.readiness_state IN ( 'indexing' , 'degraded' , 'ready' , 'unavailable' )) AND
        (:NEW.acquisition_generation >= 0 AND :NEW.acquisition_generation <= 9007199254740991) AND
        (:NEW.checkpoint_revision >= 0 AND :NEW.checkpoint_revision <= 9007199254740991) AND (:NEW.target_revision
        >= 0 AND :NEW.target_revision <= 9007199254740991) AND (:NEW.target_corpus_revision >= 0 AND
        :NEW.target_corpus_revision <= 9007199254740991) AND (:NEW.indexed_through_revision >= 0 AND
        :NEW.indexed_through_revision <= :NEW.target_corpus_revision) AND (:NEW.coverage_state IN ( 'lagging' ,
        'partial' , 'complete' ) AND ( (:NEW.coverage_state = 'complete' AND :NEW.indexed_through_revision =
        :NEW.target_corpus_revision) OR (:NEW.coverage_state = 'lagging' AND :NEW.indexed_through_revision <
        :NEW.target_corpus_revision) OR :NEW.coverage_state = 'partial' )) AND (:NEW.settled_operation_kind IS NULL
        OR :NEW.settled_operation_kind IN ( 'seed' , 'apply' , 'finalize' )) AND (:NEW.settled_batch_digest IS NULL
        OR ( length(:NEW.settled_batch_digest) = 71 AND substr(:NEW.settled_batch_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(:NEW.settled_batch_digest, 8), '[^0-9a-f]' , 'c' ) )) AND (:NEW.provider_receipt_digest
        IS NULL OR ( length(:NEW.provider_receipt_digest) = 71 AND substr(:NEW.provider_receipt_digest, 1, 7) =
        'sha256:' AND NOT REGEXP_LIKE(substr(:NEW.provider_receipt_digest, 8), '[^0-9a-f]' , 'c' ) )) AND
        (:NEW.terminal_provider_outcome IS NULL OR :NEW.terminal_provider_outcome IN ( 'not_committed' ,
        'outcome_unknown' )) AND (:NEW.terminal_provider_outcome_digest IS NULL OR (
        length(:NEW.terminal_provider_outcome_digest) = 71 AND substr(:NEW.terminal_provider_outcome_digest, 1, 7)
        = 'sha256:' AND NOT REGEXP_LIKE(substr(:NEW.terminal_provider_outcome_digest, 8), '[^0-9a-f]' , 'c' ) ))
        AND (:NEW.inflight_operation_kind IS NULL OR :NEW.inflight_operation_kind IN ( 'seed' , 'apply' ,
        'finalize' )) AND (length(TRIM(:NEW.created_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.created_at,TRIM(:NEW.created_at))=0) AND (length(TRIM(:NEW.updated_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.updated_at,TRIM(:NEW.updated_at))=0) AND (:NEW.last_acquired_at IS NULL OR
        (length(TRIM(:NEW.last_acquired_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.last_acquired_at,TRIM(:NEW.last_acquired_at))=0)) AND (:NEW.promotion_reserved_at IS
        NULL OR ( length(TRIM(:NEW.promotion_reserved_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.promotion_reserved_at,TRIM(:NEW.promotion_reserved_at))=0 )) AND (:NEW.promoted_at IS
        NULL OR (length(TRIM(:NEW.promoted_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.promoted_at,TRIM(:NEW.promoted_at))=0)) AND (:NEW.invalidated_at IS NULL OR
        (length(TRIM(:NEW.invalidated_at)) > 0 AND
        DBMS_LOB.COMPARE(:NEW.invalidated_at,TRIM(:NEW.invalidated_at))=0)) AND (((:NEW.acquisition_generation=0
        AND :NEW.last_acquired_at IS NULL) OR (:NEW.acquisition_generation>0 AND :NEW.last_acquired_at IS NOT
        NULL))) AND (( :NEW.terminal_provider_outcome IS NULL AND :NEW.terminal_provider_outcome_digest IS NULL )
        OR ( :NEW.inflight_operation_id IS NOT NULL AND :NEW.terminal_provider_outcome_digest IS NOT NULL AND ( (
        :NEW.lifecycle_state = 'invalidated' AND :NEW.terminal_provider_outcome = 'not_committed' ) OR (
        :NEW.lifecycle_state = 'outcome_unknown' AND :NEW.terminal_provider_outcome = 'outcome_unknown' ) ) )) AND
        (( :NEW.settled_operation_id IS NULL AND :NEW.settled_operation_kind IS NULL AND :NEW.settled_batch_digest
        IS NULL AND :NEW.provider_receipt_digest IS NULL ) OR ( :NEW.settled_operation_id IS NOT NULL AND
        length(TRIM(:NEW.settled_operation_id)) > 0 AND :NEW.settled_operation_kind IS NOT NULL AND
        :NEW.provider_receipt_digest IS NOT NULL AND ( (:NEW.settled_operation_kind = 'apply' AND
        :NEW.settled_batch_digest IS NOT NULL) OR ( :NEW.settled_operation_kind IN ( 'seed' , 'finalize' ) AND
        :NEW.settled_batch_digest IS NULL ) ) )) AND (( :NEW.inflight_operation_id IS NULL AND
        :NEW.inflight_operation_kind IS NULL AND :NEW.inflight_opening_acquisition_generation IS NULL AND
        :NEW.inflight_opening_checkpoint_revision IS NULL AND :NEW.inflight_opening_target_revision IS NULL AND
        :NEW.inflight_target_generation_digest IS NULL AND :NEW.inflight_base_generation_digest IS NULL AND
        :NEW.inflight_target_corpus_revision IS NULL AND :NEW.inflight_from_revision IS NULL AND
        :NEW.inflight_through_revision IS NULL AND :NEW.inflight_batch_digest IS NULL AND :NEW.inflight_opened_at
        IS NULL ) OR ( :NEW.inflight_operation_id IS NOT NULL AND length(TRIM(:NEW.inflight_operation_id)) > 0 AND
        :NEW.inflight_operation_kind IS NOT NULL AND :NEW.inflight_opening_acquisition_generation > 0 AND
        :NEW.inflight_opening_acquisition_generation <= :NEW.acquisition_generation AND
        :NEW.inflight_opening_checkpoint_revision = :NEW.checkpoint_revision AND
        :NEW.inflight_opening_target_revision <= :NEW.target_revision AND :NEW.inflight_target_generation_digest =
        :NEW.target_generation_digest AND ((:NEW.inflight_base_generation_digest IS NOT NULL AND
        JSON_VALUE(:NEW.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS NOT NULL AND
        DBMS_LOB.COMPARE(:NEW.inflight_base_generation_digest,JSON_VALUE(:NEW.authorization_json,
        '$.base_generation_digest.stringOnly()' RETURNING CLOB))=0) OR (:NEW.inflight_base_generation_digest IS
        NULL AND JSON_VALUE(:NEW.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB) IS
        NULL)) AND :NEW.inflight_target_corpus_revision >= 0 AND :NEW.inflight_target_corpus_revision <=
        :NEW.target_corpus_revision AND :NEW.inflight_from_revision >= 0 AND :NEW.inflight_through_revision >=
        :NEW.inflight_from_revision AND :NEW.inflight_opened_at IS NOT NULL AND
        length(TRIM(:NEW.inflight_opened_at)) > 0 AND ( ( :NEW.inflight_operation_kind = 'seed' AND
        :NEW.inflight_from_revision = 0 AND :NEW.inflight_batch_digest IS NULL ) OR ( :NEW.inflight_operation_kind
        = 'apply' AND :NEW.inflight_from_revision > 0 AND :NEW.inflight_through_revision <=
        :NEW.inflight_target_corpus_revision AND :NEW.inflight_batch_digest IS NOT NULL ) OR (
        :NEW.inflight_operation_kind = 'finalize' AND :NEW.inflight_from_revision =
        :NEW.inflight_target_corpus_revision AND :NEW.inflight_through_revision =
        :NEW.inflight_target_corpus_revision AND :NEW.inflight_batch_digest IS NULL ) ) )) AND
        (((:NEW.promotion_checkpoint_digest IS NULL AND :NEW.promotion_ranking_descriptor_digest IS NULL) OR
        (:NEW.promotion_checkpoint_digest IS NOT NULL AND :NEW.promotion_ranking_descriptor_digest IS NOT NULL))
        AND ((:NEW.promotion_checkpoint_digest IS NULL AND :NEW.promotion_corpus_revision IS NULL) OR
        (:NEW.promotion_checkpoint_digest IS NOT NULL AND :NEW.promotion_corpus_revision IS NOT NULL)) AND
        ((:NEW.promotion_checkpoint_digest IS NULL AND :NEW.promotion_reserved_at IS NULL) OR
        (:NEW.promotion_checkpoint_digest IS NOT NULL AND :NEW.promotion_reserved_at IS NOT NULL))) AND ((
        :NEW.lifecycle_state = 'active' AND ( (:NEW.readiness_state = 'indexing' AND :NEW.coverage_state IN (
        'lagging' , 'complete' )) OR (:NEW.readiness_state = 'degraded' AND :NEW.coverage_state = 'partial' ) ) AND
        :NEW.promotion_checkpoint_digest IS NULL AND :NEW.promoted_at IS NULL AND :NEW.invalidated_at IS NULL ) OR
        ( :NEW.lifecycle_state = 'promotion_reserved' AND :NEW.readiness_state = 'indexing' AND
        :NEW.promotion_checkpoint_digest IS NOT NULL AND :NEW.promoted_at IS NULL AND :NEW.invalidated_at IS NULL
        AND :NEW.inflight_operation_id IS NULL AND :NEW.settled_operation_kind = 'finalize' AND :NEW.coverage_state
        = 'complete' AND :NEW.promotion_corpus_revision = :NEW.target_corpus_revision ) OR ( :NEW.lifecycle_state =
        'promoted' AND :NEW.readiness_state = 'ready' AND :NEW.promotion_checkpoint_digest IS NOT NULL AND
        :NEW.promoted_at IS NOT NULL AND :NEW.invalidated_at IS NULL AND :NEW.inflight_operation_id IS NULL AND
        :NEW.settled_operation_kind = 'finalize' AND :NEW.coverage_state = 'complete' AND
        :NEW.promotion_corpus_revision = :NEW.target_corpus_revision ) OR ( :NEW.lifecycle_state = 'invalidated'
        AND :NEW.readiness_state = 'unavailable' AND :NEW.invalidated_at IS NOT NULL ) OR ( :NEW.lifecycle_state =
        'outcome_unknown' AND :NEW.readiness_state = 'unavailable' AND :NEW.invalidated_at IS NULL AND
        :NEW.promoted_at IS NULL AND :NEW.promotion_checkpoint_digest IS NULL AND :NEW.inflight_operation_id IS NOT
        NULL AND :NEW.terminal_provider_outcome = 'outcome_unknown' AND :NEW.terminal_provider_outcome_digest IS
        NOT NULL ));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Invalid relevance projection shape'); END IF;
END;
/
