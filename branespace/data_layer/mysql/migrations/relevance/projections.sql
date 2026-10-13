-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE relevance_host_projection_coordination (
    coordination_sequence BIGINT AUTO_INCREMENT UNIQUE,
    job_id VARCHAR(36) PRIMARY KEY,
    authorization_json LONGTEXT NOT NULL CHECK (JSON_VALID(authorization_json)=1),
    authorization_digest VARCHAR(71) NOT NULL UNIQUE,
    operation_route_digest VARCHAR(71) NOT NULL,
    maintenance_route_digest VARCHAR(71) NOT NULL,
    source_authority_id LONGTEXT NOT NULL,
    source_corpus_id LONGTEXT NOT NULL,
    provider_id LONGTEXT NOT NULL,
    provider_plugin_id LONGTEXT NOT NULL,
    provider_runtime_artifact_digest VARCHAR(71) NOT NULL,
    embedding_target_digest VARCHAR(71) NOT NULL,
    embedding_binding_digest VARCHAR(71) NOT NULL,
    target_generation BIGINT NOT NULL,
    target_generation_digest VARCHAR(71) NOT NULL UNIQUE,
    lifecycle_state VARCHAR(32) NOT NULL,
    readiness_state VARCHAR(32) NOT NULL,
    acquisition_generation BIGINT DEFAULT 0 NOT NULL,
    checkpoint_revision BIGINT DEFAULT 0 NOT NULL,
    target_revision BIGINT DEFAULT 0 NOT NULL,
    target_corpus_revision BIGINT NOT NULL,
    indexed_through_revision BIGINT DEFAULT 0 NOT NULL,
    coverage_state VARCHAR(32) NOT NULL,
    settled_operation_id LONGTEXT,
    settled_operation_kind VARCHAR(32),
    settled_batch_digest VARCHAR(71),
    provider_receipt_digest VARCHAR(71),
    terminal_provider_outcome VARCHAR(32),
    terminal_provider_outcome_digest VARCHAR(71),
    inflight_operation_id LONGTEXT,
    inflight_operation_kind VARCHAR(32),
    inflight_opening_acquisition_generation BIGINT,
    inflight_opening_checkpoint_revision BIGINT,
    inflight_opening_target_revision BIGINT,
    inflight_target_generation_digest VARCHAR(71),
    inflight_base_generation_digest VARCHAR(71),
    inflight_target_corpus_revision BIGINT,
    inflight_from_revision BIGINT,
    inflight_through_revision BIGINT,
    inflight_batch_digest VARCHAR(71),
    inflight_opened_at LONGTEXT,
    promotion_checkpoint_digest VARCHAR(71),
    promotion_ranking_descriptor_digest VARCHAR(71),
    promotion_corpus_revision BIGINT,
    created_at LONGTEXT NOT NULL,
    updated_at LONGTEXT NOT NULL,
    last_acquired_at LONGTEXT,
    promotion_reserved_at LONGTEXT,
    promoted_at LONGTEXT,
    invalidated_at LONGTEXT,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_host_projection_abandonments (
    job_id VARCHAR(36) PRIMARY KEY,
    event_id VARCHAR(512) NOT NULL UNIQUE,
    request_digest VARCHAR(71) NOT NULL,
    provider_receipt_digest VARCHAR(71) NOT NULL,
    provider_runtime_artifact_digest VARCHAR(71) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_projection_recovery ON relevance_host_projection_coordination (lifecycle_state,
    job_id)
/
CREATE TRIGGER relevance_projection_shape_ins BEFORE INSERT ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        (length(TRIM(NEW.job_id)) > 0 AND NEW.job_id = TRIM(NEW.job_id)) AND ((JSON_VALID(NEW.authorization_json)) AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END) = 'object' AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.job_authorization.v1')=0 AND (JSON_VALUE(NEW.authorization_json, '$.schema_version' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) = 1 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END),NEW.job_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.v1')=0) AND (length(NEW.authorization_digest) = 71 AND
        substr(NEW.authorization_digest, 1, 7) = 'sha256:' AND NOT REGEXP_LIKE(substr(NEW.authorization_digest,
        8), '[^0-9a-f]' , 'c' )) AND (length(NEW.operation_route_digest) = 71 AND
        substr(NEW.operation_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.operation_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.operation_route_digest)=0) AND (length(NEW.maintenance_route_digest) = 71 AND
        substr(NEW.maintenance_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.maintenance_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.maintenance_route_digest)=0) AND (length(TRIM(NEW.source_authority_id)) > 0 AND
        STRCMP(NEW.source_authority_id,TRIM(NEW.source_authority_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_authority_id)=0) AND (length(TRIM(NEW.source_corpus_id)) > 0 AND
        STRCMP(NEW.source_corpus_id,TRIM(NEW.source_corpus_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_corpus_id)=0) AND (length(TRIM(NEW.provider_id)) > 0 AND
        STRCMP(NEW.provider_id,TRIM(NEW.provider_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0) AND (length(TRIM(NEW.provider_plugin_id)) > 0 AND
        STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0) AND (length(NEW.provider_runtime_artifact_digest) = 71 AND
        substr(NEW.provider_runtime_artifact_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.provider_runtime_artifact_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin) END),NEW.provider_runtime_artifact_digest)=0) AND (length(NEW.embedding_target_digest) = 71
        AND substr(NEW.embedding_target_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.embedding_target_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_target_digest)=0) AND (length(NEW.embedding_binding_digest) = 71 AND
        substr(NEW.embedding_binding_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.embedding_binding_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_binding_digest)=0) AND (NEW.target_generation > 0 AND NEW.target_generation <=
        9007199254740991 AND (JSON_VALUE(NEW.authorization_json, '$.target_generation.generation' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) = NEW.target_generation) AND (length(NEW.target_generation_digest) = 71 AND
        substr(NEW.target_generation_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.target_generation_digest, 8), '[^0-9a-f]' , 'c' )) AND (NEW.lifecycle_state IN (
        'active' , 'promotion_reserved' , 'promoted' , 'invalidated' , 'outcome_unknown' )) AND
        (NEW.readiness_state IN ( 'indexing' , 'degraded' , 'ready' , 'unavailable' )) AND
        (NEW.acquisition_generation >= 0 AND NEW.acquisition_generation <= 9007199254740991) AND
        (NEW.checkpoint_revision >= 0 AND NEW.checkpoint_revision <= 9007199254740991) AND (NEW.target_revision
        >= 0 AND NEW.target_revision <= 9007199254740991) AND (NEW.target_corpus_revision >= 0 AND
        NEW.target_corpus_revision <= 9007199254740991) AND (NEW.indexed_through_revision >= 0 AND
        NEW.indexed_through_revision <= NEW.target_corpus_revision) AND (NEW.coverage_state IN ( 'lagging' ,
        'partial' , 'complete' ) AND ( (NEW.coverage_state = 'complete' AND NEW.indexed_through_revision =
        NEW.target_corpus_revision) OR (NEW.coverage_state = 'lagging' AND NEW.indexed_through_revision <
        NEW.target_corpus_revision) OR NEW.coverage_state = 'partial' )) AND (NEW.settled_operation_kind IS NULL
        OR NEW.settled_operation_kind IN ( 'seed' , 'apply' , 'finalize' )) AND (NEW.settled_batch_digest IS NULL
        OR ( length(NEW.settled_batch_digest) = 71 AND substr(NEW.settled_batch_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.settled_batch_digest, 8), '[^0-9a-f]' , 'c' ) )) AND (NEW.provider_receipt_digest
        IS NULL OR ( length(NEW.provider_receipt_digest) = 71 AND substr(NEW.provider_receipt_digest, 1, 7) =
        'sha256:' AND NOT REGEXP_LIKE(substr(NEW.provider_receipt_digest, 8), '[^0-9a-f]' , 'c' ) )) AND
        (NEW.terminal_provider_outcome IS NULL OR NEW.terminal_provider_outcome IN ( 'not_committed' ,
        'outcome_unknown' )) AND (NEW.terminal_provider_outcome_digest IS NULL OR (
        length(NEW.terminal_provider_outcome_digest) = 71 AND substr(NEW.terminal_provider_outcome_digest, 1, 7)
        = 'sha256:' AND NOT REGEXP_LIKE(substr(NEW.terminal_provider_outcome_digest, 8), '[^0-9a-f]' , 'c' ) ))
        AND (NEW.inflight_operation_kind IS NULL OR NEW.inflight_operation_kind IN ( 'seed' , 'apply' ,
        'finalize' )) AND (length(TRIM(NEW.created_at)) > 0 AND
        STRCMP(NEW.created_at,TRIM(NEW.created_at))=0) AND (length(TRIM(NEW.updated_at)) > 0 AND
        STRCMP(NEW.updated_at,TRIM(NEW.updated_at))=0) AND (NEW.last_acquired_at IS NULL OR
        (length(TRIM(NEW.last_acquired_at)) > 0 AND
        STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))=0)) AND (NEW.promotion_reserved_at IS
        NULL OR ( length(TRIM(NEW.promotion_reserved_at)) > 0 AND
        STRCMP(NEW.promotion_reserved_at,TRIM(NEW.promotion_reserved_at))=0 )) AND (NEW.promoted_at IS
        NULL OR (length(TRIM(NEW.promoted_at)) > 0 AND
        STRCMP(NEW.promoted_at,TRIM(NEW.promoted_at))=0)) AND (NEW.invalidated_at IS NULL OR
        (length(TRIM(NEW.invalidated_at)) > 0 AND
        STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))=0)) AND (((NEW.acquisition_generation=0
        AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT
        NULL))) AND (( NEW.terminal_provider_outcome IS NULL AND NEW.terminal_provider_outcome_digest IS NULL )
        OR ( NEW.inflight_operation_id IS NOT NULL AND NEW.terminal_provider_outcome_digest IS NOT NULL AND ( (
        NEW.lifecycle_state = 'invalidated' AND NEW.terminal_provider_outcome = 'not_committed' ) OR (
        NEW.lifecycle_state = 'outcome_unknown' AND NEW.terminal_provider_outcome = 'outcome_unknown' ) ) )) AND
        (( NEW.settled_operation_id IS NULL AND NEW.settled_operation_kind IS NULL AND NEW.settled_batch_digest
        IS NULL AND NEW.provider_receipt_digest IS NULL ) OR ( NEW.settled_operation_id IS NOT NULL AND
        length(TRIM(NEW.settled_operation_id)) > 0 AND NEW.settled_operation_kind IS NOT NULL AND
        NEW.provider_receipt_digest IS NOT NULL AND ( (NEW.settled_operation_kind = 'apply' AND
        NEW.settled_batch_digest IS NOT NULL) OR ( NEW.settled_operation_kind IN ( 'seed' , 'finalize' ) AND
        NEW.settled_batch_digest IS NULL ) ) )) AND (( NEW.inflight_operation_id IS NULL AND
        NEW.inflight_operation_kind IS NULL AND NEW.inflight_opening_acquisition_generation IS NULL AND
        NEW.inflight_opening_checkpoint_revision IS NULL AND NEW.inflight_opening_target_revision IS NULL AND
        NEW.inflight_target_generation_digest IS NULL AND NEW.inflight_base_generation_digest IS NULL AND
        NEW.inflight_target_corpus_revision IS NULL AND NEW.inflight_from_revision IS NULL AND
        NEW.inflight_through_revision IS NULL AND NEW.inflight_batch_digest IS NULL AND NEW.inflight_opened_at
        IS NULL ) OR ( NEW.inflight_operation_id IS NOT NULL AND length(TRIM(NEW.inflight_operation_id)) > 0 AND
        NEW.inflight_operation_kind IS NOT NULL AND NEW.inflight_opening_acquisition_generation > 0 AND
        NEW.inflight_opening_acquisition_generation <= NEW.acquisition_generation AND
        NEW.inflight_opening_checkpoint_revision = NEW.checkpoint_revision AND
        NEW.inflight_opening_target_revision <= NEW.target_revision AND NEW.inflight_target_generation_digest =
        NEW.target_generation_digest AND ((NEW.inflight_base_generation_digest IS NOT NULL AND
        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND
        STRCMP(NEW.inflight_base_generation_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END))=0) OR (NEW.inflight_base_generation_digest IS
        NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS
        NULL)) AND NEW.inflight_target_corpus_revision >= 0 AND NEW.inflight_target_corpus_revision <=
        NEW.target_corpus_revision AND NEW.inflight_from_revision >= 0 AND NEW.inflight_through_revision >=
        NEW.inflight_from_revision AND NEW.inflight_opened_at IS NOT NULL AND
        length(TRIM(NEW.inflight_opened_at)) > 0 AND ( ( NEW.inflight_operation_kind = 'seed' AND
        NEW.inflight_from_revision = 0 AND NEW.inflight_batch_digest IS NULL ) OR ( NEW.inflight_operation_kind
        = 'apply' AND NEW.inflight_from_revision > 0 AND NEW.inflight_through_revision <=
        NEW.inflight_target_corpus_revision AND NEW.inflight_batch_digest IS NOT NULL ) OR (
        NEW.inflight_operation_kind = 'finalize' AND NEW.inflight_from_revision =
        NEW.inflight_target_corpus_revision AND NEW.inflight_through_revision =
        NEW.inflight_target_corpus_revision AND NEW.inflight_batch_digest IS NULL ) ) )) AND
        (((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_ranking_descriptor_digest IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_ranking_descriptor_digest IS NOT NULL))
        AND ((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_corpus_revision IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_corpus_revision IS NOT NULL)) AND
        ((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_reserved_at IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_reserved_at IS NOT NULL))) AND ((
        NEW.lifecycle_state = 'active' AND ( (NEW.readiness_state = 'indexing' AND NEW.coverage_state IN (
        'lagging' , 'complete' )) OR (NEW.readiness_state = 'degraded' AND NEW.coverage_state = 'partial' ) ) AND
        NEW.promotion_checkpoint_digest IS NULL AND NEW.promoted_at IS NULL AND NEW.invalidated_at IS NULL ) OR
        ( NEW.lifecycle_state = 'promotion_reserved' AND NEW.readiness_state = 'indexing' AND
        NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promoted_at IS NULL AND NEW.invalidated_at IS NULL
        AND NEW.inflight_operation_id IS NULL AND NEW.settled_operation_kind = 'finalize' AND NEW.coverage_state
        = 'complete' AND NEW.promotion_corpus_revision = NEW.target_corpus_revision ) OR ( NEW.lifecycle_state =
        'promoted' AND NEW.readiness_state = 'ready' AND NEW.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promoted_at IS NOT NULL AND NEW.invalidated_at IS NULL AND NEW.inflight_operation_id IS NULL AND
        NEW.settled_operation_kind = 'finalize' AND NEW.coverage_state = 'complete' AND
        NEW.promotion_corpus_revision = NEW.target_corpus_revision ) OR ( NEW.lifecycle_state = 'invalidated'
        AND NEW.readiness_state = 'unavailable' AND NEW.invalidated_at IS NOT NULL ) OR ( NEW.lifecycle_state =
        'outcome_unknown' AND NEW.readiness_state = 'unavailable' AND NEW.invalidated_at IS NULL AND
        NEW.promoted_at IS NULL AND NEW.promotion_checkpoint_digest IS NULL AND NEW.inflight_operation_id IS NOT
        NULL AND NEW.terminal_provider_outcome = 'outcome_unknown' AND NEW.terminal_provider_outcome_digest IS
        NOT NULL ));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Invalid relevance projection shape'; END IF;
END
/
CREATE TRIGGER relevance_projection_shape_upd BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        (length(TRIM(NEW.job_id)) > 0 AND NEW.job_id = TRIM(NEW.job_id)) AND ((JSON_VALID(NEW.authorization_json)) AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END) = 'object' AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.job_authorization.v1')=0 AND (JSON_VALUE(NEW.authorization_json, '$.schema_version' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) = 1 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END),NEW.job_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.v1')=0) AND (length(NEW.authorization_digest) = 71 AND
        substr(NEW.authorization_digest, 1, 7) = 'sha256:' AND NOT REGEXP_LIKE(substr(NEW.authorization_digest,
        8), '[^0-9a-f]' , 'c' )) AND (length(NEW.operation_route_digest) = 71 AND
        substr(NEW.operation_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.operation_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.operation_route_digest)=0) AND (length(NEW.maintenance_route_digest) = 71 AND
        substr(NEW.maintenance_route_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.maintenance_route_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.maintenance_route_digest)=0) AND (length(TRIM(NEW.source_authority_id)) > 0 AND
        STRCMP(NEW.source_authority_id,TRIM(NEW.source_authority_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_authority_id)=0) AND (length(TRIM(NEW.source_corpus_id)) > 0 AND
        STRCMP(NEW.source_corpus_id,TRIM(NEW.source_corpus_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_corpus_id)=0) AND (length(TRIM(NEW.provider_id)) > 0 AND
        STRCMP(NEW.provider_id,TRIM(NEW.provider_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0) AND (length(TRIM(NEW.provider_plugin_id)) > 0 AND
        STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0) AND (length(NEW.provider_runtime_artifact_digest) = 71 AND
        substr(NEW.provider_runtime_artifact_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.provider_runtime_artifact_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin) END),NEW.provider_runtime_artifact_digest)=0) AND (length(NEW.embedding_target_digest) = 71
        AND substr(NEW.embedding_target_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.embedding_target_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_target_digest)=0) AND (length(NEW.embedding_binding_digest) = 71 AND
        substr(NEW.embedding_binding_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.embedding_binding_digest, 8), '[^0-9a-f]' , 'c' ) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_binding_digest)=0) AND (NEW.target_generation > 0 AND NEW.target_generation <=
        9007199254740991 AND (JSON_VALUE(NEW.authorization_json, '$.target_generation.generation' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) = NEW.target_generation) AND (length(NEW.target_generation_digest) = 71 AND
        substr(NEW.target_generation_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.target_generation_digest, 8), '[^0-9a-f]' , 'c' )) AND (NEW.lifecycle_state IN (
        'active' , 'promotion_reserved' , 'promoted' , 'invalidated' , 'outcome_unknown' )) AND
        (NEW.readiness_state IN ( 'indexing' , 'degraded' , 'ready' , 'unavailable' )) AND
        (NEW.acquisition_generation >= 0 AND NEW.acquisition_generation <= 9007199254740991) AND
        (NEW.checkpoint_revision >= 0 AND NEW.checkpoint_revision <= 9007199254740991) AND (NEW.target_revision
        >= 0 AND NEW.target_revision <= 9007199254740991) AND (NEW.target_corpus_revision >= 0 AND
        NEW.target_corpus_revision <= 9007199254740991) AND (NEW.indexed_through_revision >= 0 AND
        NEW.indexed_through_revision <= NEW.target_corpus_revision) AND (NEW.coverage_state IN ( 'lagging' ,
        'partial' , 'complete' ) AND ( (NEW.coverage_state = 'complete' AND NEW.indexed_through_revision =
        NEW.target_corpus_revision) OR (NEW.coverage_state = 'lagging' AND NEW.indexed_through_revision <
        NEW.target_corpus_revision) OR NEW.coverage_state = 'partial' )) AND (NEW.settled_operation_kind IS NULL
        OR NEW.settled_operation_kind IN ( 'seed' , 'apply' , 'finalize' )) AND (NEW.settled_batch_digest IS NULL
        OR ( length(NEW.settled_batch_digest) = 71 AND substr(NEW.settled_batch_digest, 1, 7) = 'sha256:' AND NOT
        REGEXP_LIKE(substr(NEW.settled_batch_digest, 8), '[^0-9a-f]' , 'c' ) )) AND (NEW.provider_receipt_digest
        IS NULL OR ( length(NEW.provider_receipt_digest) = 71 AND substr(NEW.provider_receipt_digest, 1, 7) =
        'sha256:' AND NOT REGEXP_LIKE(substr(NEW.provider_receipt_digest, 8), '[^0-9a-f]' , 'c' ) )) AND
        (NEW.terminal_provider_outcome IS NULL OR NEW.terminal_provider_outcome IN ( 'not_committed' ,
        'outcome_unknown' )) AND (NEW.terminal_provider_outcome_digest IS NULL OR (
        length(NEW.terminal_provider_outcome_digest) = 71 AND substr(NEW.terminal_provider_outcome_digest, 1, 7)
        = 'sha256:' AND NOT REGEXP_LIKE(substr(NEW.terminal_provider_outcome_digest, 8), '[^0-9a-f]' , 'c' ) ))
        AND (NEW.inflight_operation_kind IS NULL OR NEW.inflight_operation_kind IN ( 'seed' , 'apply' ,
        'finalize' )) AND (length(TRIM(NEW.created_at)) > 0 AND
        STRCMP(NEW.created_at,TRIM(NEW.created_at))=0) AND (length(TRIM(NEW.updated_at)) > 0 AND
        STRCMP(NEW.updated_at,TRIM(NEW.updated_at))=0) AND (NEW.last_acquired_at IS NULL OR
        (length(TRIM(NEW.last_acquired_at)) > 0 AND
        STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))=0)) AND (NEW.promotion_reserved_at IS
        NULL OR ( length(TRIM(NEW.promotion_reserved_at)) > 0 AND
        STRCMP(NEW.promotion_reserved_at,TRIM(NEW.promotion_reserved_at))=0 )) AND (NEW.promoted_at IS
        NULL OR (length(TRIM(NEW.promoted_at)) > 0 AND
        STRCMP(NEW.promoted_at,TRIM(NEW.promoted_at))=0)) AND (NEW.invalidated_at IS NULL OR
        (length(TRIM(NEW.invalidated_at)) > 0 AND
        STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))=0)) AND (((NEW.acquisition_generation=0
        AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT
        NULL))) AND (( NEW.terminal_provider_outcome IS NULL AND NEW.terminal_provider_outcome_digest IS NULL )
        OR ( NEW.inflight_operation_id IS NOT NULL AND NEW.terminal_provider_outcome_digest IS NOT NULL AND ( (
        NEW.lifecycle_state = 'invalidated' AND NEW.terminal_provider_outcome = 'not_committed' ) OR (
        NEW.lifecycle_state = 'outcome_unknown' AND NEW.terminal_provider_outcome = 'outcome_unknown' ) ) )) AND
        (( NEW.settled_operation_id IS NULL AND NEW.settled_operation_kind IS NULL AND NEW.settled_batch_digest
        IS NULL AND NEW.provider_receipt_digest IS NULL ) OR ( NEW.settled_operation_id IS NOT NULL AND
        length(TRIM(NEW.settled_operation_id)) > 0 AND NEW.settled_operation_kind IS NOT NULL AND
        NEW.provider_receipt_digest IS NOT NULL AND ( (NEW.settled_operation_kind = 'apply' AND
        NEW.settled_batch_digest IS NOT NULL) OR ( NEW.settled_operation_kind IN ( 'seed' , 'finalize' ) AND
        NEW.settled_batch_digest IS NULL ) ) )) AND (( NEW.inflight_operation_id IS NULL AND
        NEW.inflight_operation_kind IS NULL AND NEW.inflight_opening_acquisition_generation IS NULL AND
        NEW.inflight_opening_checkpoint_revision IS NULL AND NEW.inflight_opening_target_revision IS NULL AND
        NEW.inflight_target_generation_digest IS NULL AND NEW.inflight_base_generation_digest IS NULL AND
        NEW.inflight_target_corpus_revision IS NULL AND NEW.inflight_from_revision IS NULL AND
        NEW.inflight_through_revision IS NULL AND NEW.inflight_batch_digest IS NULL AND NEW.inflight_opened_at
        IS NULL ) OR ( NEW.inflight_operation_id IS NOT NULL AND length(TRIM(NEW.inflight_operation_id)) > 0 AND
        NEW.inflight_operation_kind IS NOT NULL AND NEW.inflight_opening_acquisition_generation > 0 AND
        NEW.inflight_opening_acquisition_generation <= NEW.acquisition_generation AND
        NEW.inflight_opening_checkpoint_revision = NEW.checkpoint_revision AND
        NEW.inflight_opening_target_revision <= NEW.target_revision AND NEW.inflight_target_generation_digest =
        NEW.target_generation_digest AND ((NEW.inflight_base_generation_digest IS NOT NULL AND
        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND
        STRCMP(NEW.inflight_base_generation_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END))=0) OR (NEW.inflight_base_generation_digest IS
        NULL AND (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS
        NULL)) AND NEW.inflight_target_corpus_revision >= 0 AND NEW.inflight_target_corpus_revision <=
        NEW.target_corpus_revision AND NEW.inflight_from_revision >= 0 AND NEW.inflight_through_revision >=
        NEW.inflight_from_revision AND NEW.inflight_opened_at IS NOT NULL AND
        length(TRIM(NEW.inflight_opened_at)) > 0 AND ( ( NEW.inflight_operation_kind = 'seed' AND
        NEW.inflight_from_revision = 0 AND NEW.inflight_batch_digest IS NULL ) OR ( NEW.inflight_operation_kind
        = 'apply' AND NEW.inflight_from_revision > 0 AND NEW.inflight_through_revision <=
        NEW.inflight_target_corpus_revision AND NEW.inflight_batch_digest IS NOT NULL ) OR (
        NEW.inflight_operation_kind = 'finalize' AND NEW.inflight_from_revision =
        NEW.inflight_target_corpus_revision AND NEW.inflight_through_revision =
        NEW.inflight_target_corpus_revision AND NEW.inflight_batch_digest IS NULL ) ) )) AND
        (((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_ranking_descriptor_digest IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_ranking_descriptor_digest IS NOT NULL))
        AND ((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_corpus_revision IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_corpus_revision IS NOT NULL)) AND
        ((NEW.promotion_checkpoint_digest IS NULL AND NEW.promotion_reserved_at IS NULL) OR
        (NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promotion_reserved_at IS NOT NULL))) AND ((
        NEW.lifecycle_state = 'active' AND ( (NEW.readiness_state = 'indexing' AND NEW.coverage_state IN (
        'lagging' , 'complete' )) OR (NEW.readiness_state = 'degraded' AND NEW.coverage_state = 'partial' ) ) AND
        NEW.promotion_checkpoint_digest IS NULL AND NEW.promoted_at IS NULL AND NEW.invalidated_at IS NULL ) OR
        ( NEW.lifecycle_state = 'promotion_reserved' AND NEW.readiness_state = 'indexing' AND
        NEW.promotion_checkpoint_digest IS NOT NULL AND NEW.promoted_at IS NULL AND NEW.invalidated_at IS NULL
        AND NEW.inflight_operation_id IS NULL AND NEW.settled_operation_kind = 'finalize' AND NEW.coverage_state
        = 'complete' AND NEW.promotion_corpus_revision = NEW.target_corpus_revision ) OR ( NEW.lifecycle_state =
        'promoted' AND NEW.readiness_state = 'ready' AND NEW.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promoted_at IS NOT NULL AND NEW.invalidated_at IS NULL AND NEW.inflight_operation_id IS NULL AND
        NEW.settled_operation_kind = 'finalize' AND NEW.coverage_state = 'complete' AND
        NEW.promotion_corpus_revision = NEW.target_corpus_revision ) OR ( NEW.lifecycle_state = 'invalidated'
        AND NEW.readiness_state = 'unavailable' AND NEW.invalidated_at IS NOT NULL ) OR ( NEW.lifecycle_state =
        'outcome_unknown' AND NEW.readiness_state = 'unavailable' AND NEW.invalidated_at IS NULL AND
        NEW.promoted_at IS NULL AND NEW.promotion_checkpoint_digest IS NULL AND NEW.inflight_operation_id IS NOT
        NULL AND NEW.terminal_provider_outcome = 'outcome_unknown' AND NEW.terminal_provider_outcome_digest IS
        NOT NULL ));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Invalid relevance projection shape'; END IF;
END
/
