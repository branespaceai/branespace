-- Native MySQL schema; slash-only lines delimit statements.
CREATE TRIGGER jobs_relevance_projection_identity_guard BEFORE UPDATE ON jobs FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.id <=> OLD.id) OR NOT (NEW.job_type <=> OLD.job_type) OR NOT (NEW.payload_json <=> OLD.payload_json)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE job_id = OLD.id )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='authorized host relevance projection Job identity is immutable'; END IF;
END
/
CREATE TRIGGER jobs_relevance_projection_terminal_guard BEFORE UPDATE ON jobs FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    
IF NOT (NEW.state <=> OLD.state) THEN
SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT (((STRCMP(OLD.job_type,'relevance.projection.host_local.v1')=0 OR
        STRCMP(NEW.job_type,'relevance.projection.host_local.v1')=0) AND NEW.state IN ( 'completed' ,
        'failed' , 'cancelled' ) AND NOT ( (NEW.state = 'completed' AND EXISTS ( SELECT 1 FROM
        relevance_host_projection_coordination WHERE job_id = OLD.id AND promoted_at IS NOT NULL )) OR (NEW.state
        IN ( 'failed' , 'cancelled' ) AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination WHERE
        job_id = OLD.id AND lifecycle_state = 'invalidated' )) OR (NEW.state = 'failed' AND EXISTS ( SELECT 1
        FROM relevance_host_projection_abandonments WHERE job_id = OLD.id )) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection coordination must terminalize first'; END IF;
END IF;
END
/
CREATE TRIGGER jobs_relevance_projection_terminal_insert_guard BEFORE INSERT ON jobs FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((STRCMP(NEW.job_type,'relevance.projection.host_local.v1')=0 AND NEW.state IN (
        'completed' , 'failed' , 'cancelled' )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection Job cannot begin terminal'; END IF;
END
/
CREATE TRIGGER relevance_projection_acquisition_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.acquisition_generation <=> OLD.acquisition_generation) OR NOT (NEW.last_acquired_at <=> OLD.last_acquired_at)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ( OLD.lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND NEW.lifecycle_state =
        OLD.lifecycle_state AND NEW.acquisition_generation = OLD.acquisition_generation + 1 AND
        NEW.last_acquired_at IS NOT NULL AND NEW.checkpoint_revision = OLD.checkpoint_revision AND
        NEW.target_revision = OLD.target_revision AND NEW.target_corpus_revision = OLD.target_corpus_revision
        AND NEW.indexed_through_revision = OLD.indexed_through_revision AND NEW.coverage_state =
        OLD.coverage_state AND ((NEW.settled_operation_id IS NOT NULL AND OLD.settled_operation_id IS NOT NULL
        AND STRCMP(NEW.settled_operation_id,OLD.settled_operation_id)=0) OR (NEW.settled_operation_id
        IS NULL AND OLD.settled_operation_id IS NULL)) AND ((NEW.inflight_operation_id IS NOT NULL AND
        OLD.inflight_operation_id IS NOT NULL AND
        STRCMP(NEW.inflight_operation_id,OLD.inflight_operation_id)=0) OR (NEW.inflight_operation_id
        IS NULL AND OLD.inflight_operation_id IS NULL)) AND ((NEW.promotion_checkpoint_digest IS NOT NULL AND
        OLD.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promotion_checkpoint_digest=OLD.promotion_checkpoint_digest) OR (NEW.promotion_checkpoint_digest IS
        NULL AND OLD.promotion_checkpoint_digest IS NULL)) AND ((NEW.promotion_reserved_at IS NOT NULL AND
        OLD.promotion_reserved_at IS NOT NULL AND
        STRCMP(NEW.promotion_reserved_at,OLD.promotion_reserved_at)=0) OR (NEW.promotion_reserved_at
        IS NULL AND OLD.promotion_reserved_at IS NULL)) AND ((NEW.promoted_at IS NOT NULL AND OLD.promoted_at IS
        NOT NULL AND STRCMP(NEW.promoted_at,OLD.promoted_at)=0) OR (NEW.promoted_at IS NULL AND
        OLD.promoted_at IS NULL)) AND ((NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND
        STRCMP(NEW.invalidated_at,OLD.invalidated_at)=0) OR (NEW.invalidated_at IS NULL AND
        OLD.invalidated_at IS NULL)) AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = OLD.job_id AND
        STRCMP(jobs.job_type,'relevance.projection.host_local.v1')=0 AND jobs.state IN ( 'queued' ,
        'running' ) ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='invalid host relevance projection acquisition'; END IF;
END
/
CREATE TRIGGER relevance_projection_checkpoint_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.checkpoint_revision <=> OLD.checkpoint_revision) OR NOT (NEW.indexed_through_revision <=> OLD.indexed_through_revision) OR NOT (NEW.coverage_state <=> OLD.coverage_state) OR NOT (NEW.settled_operation_id <=> OLD.settled_operation_id) OR NOT (NEW.settled_operation_kind <=> OLD.settled_operation_kind) OR NOT (NEW.settled_batch_digest <=> OLD.settled_batch_digest) OR NOT (NEW.provider_receipt_digest <=> OLD.provider_receipt_digest)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((NEW.checkpoint_revision IS NOT NULL AND OLD.checkpoint_revision IS NOT NULL AND
        NEW.checkpoint_revision=OLD.checkpoint_revision) OR (NEW.checkpoint_revision IS NULL AND
        OLD.checkpoint_revision IS NULL)) AND NOT ( OLD.lifecycle_state = 'active' AND NEW.lifecycle_state =
        OLD.lifecycle_state AND OLD.inflight_operation_id IS NOT NULL AND NEW.inflight_operation_id IS NULL AND
        NEW.acquisition_generation = OLD.acquisition_generation AND NEW.checkpoint_revision =
        OLD.checkpoint_revision + 1 AND NEW.target_revision = OLD.target_revision AND
        NEW.target_corpus_revision = OLD.target_corpus_revision AND NEW.indexed_through_revision =
        OLD.inflight_through_revision AND STRCMP(NEW.settled_operation_id,OLD.inflight_operation_id)=0
        AND NEW.settled_operation_kind = OLD.inflight_operation_kind AND ((NEW.settled_batch_digest IS NOT NULL
        AND OLD.inflight_batch_digest IS NOT NULL AND NEW.settled_batch_digest=OLD.inflight_batch_digest) OR
        (NEW.settled_batch_digest IS NULL AND OLD.inflight_batch_digest IS NULL)) AND
        NEW.provider_receipt_digest IS NOT NULL AND ( ( OLD.inflight_operation_kind = 'finalize' AND
        NEW.coverage_state = 'partial' ) OR NEW.coverage_state = CASE WHEN NEW.indexed_through_revision =
        NEW.target_corpus_revision THEN 'complete' ELSE 'lagging' END ) AND EXISTS ( SELECT 1 FROM jobs WHERE
        jobs.id = OLD.job_id AND STRCMP(jobs.job_type,'relevance.projection.host_local.v1')=0 AND
        jobs.state IN ( 'queued' , 'running' ) ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='invalid host relevance projection checkpoint transition'; END IF;
END
/
CREATE TRIGGER relevance_projection_identity_immutable BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.coordination_sequence <=> OLD.coordination_sequence) OR NOT (NEW.job_id <=> OLD.job_id) OR NOT (NEW.authorization_json <=> OLD.authorization_json) OR NOT (NEW.authorization_digest <=> OLD.authorization_digest) OR NOT (NEW.operation_route_digest <=> OLD.operation_route_digest) OR NOT (NEW.maintenance_route_digest <=> OLD.maintenance_route_digest) OR NOT (NEW.source_authority_id <=> OLD.source_authority_id) OR NOT (NEW.source_corpus_id <=> OLD.source_corpus_id) OR NOT (NEW.provider_id <=> OLD.provider_id) OR NOT (NEW.provider_plugin_id <=> OLD.provider_plugin_id) OR NOT (NEW.provider_runtime_artifact_digest <=> OLD.provider_runtime_artifact_digest) OR NOT (NEW.target_generation <=> OLD.target_generation) OR NOT (NEW.target_generation_digest <=> OLD.target_generation_digest) OR NOT (NEW.created_at <=> OLD.created_at)) THEN LEAVE guard_block; END IF;
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection identity is immutable';
END
/
CREATE TRIGGER relevance_projection_insert_guard BEFORE INSERT ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NEW.lifecycle_state != 'active' OR NEW.readiness_state != 'indexing' OR NEW.acquisition_generation
        != 0 OR NEW.checkpoint_revision != 0 OR NEW.target_revision != 0 OR NEW.indexed_through_revision != 0 OR
        NEW.coverage_state != CASE WHEN NEW.target_corpus_revision = 0 THEN 'complete' ELSE 'lagging' END OR
        NEW.settled_operation_id IS NOT NULL OR NEW.inflight_operation_id IS NOT NULL OR
        NEW.terminal_provider_outcome IS NOT NULL OR NEW.terminal_provider_outcome_digest IS NOT NULL OR
        NEW.promotion_checkpoint_digest IS NOT NULL OR NEW.last_acquired_at IS NOT NULL OR
        NEW.promotion_reserved_at IS NOT NULL OR NEW.promoted_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
        OR NOT ((NEW.created_at IS NOT NULL AND NEW.updated_at IS NOT NULL AND
        STRCMP(NEW.created_at,NEW.updated_at)=0) OR (NEW.created_at IS NULL AND NEW.updated_at IS
        NULL))));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection must begin active'; END IF;
END
/
CREATE TRIGGER relevance_projection_insert_job_guard BEFORE INSERT ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT (((SELECT COUNT(*) FROM JSON_TABLE(NEW.authorization_json, '$.*' COLUMNS (member_number FOR ORDINALITY)) AS json_members) != 24 OR NOT EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = NEW.job_id AND
        STRCMP(jobs.job_type,'relevance.projection.host_local.v1')=0 AND jobs.state IN ( 'queued' ,
        'running' ) AND (JSON_VALID(jobs.payload_json)=1) AND (CASE (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$')) COLLATE utf8mb4_0900_bin)) END) = 'object' AND (SELECT COUNT(*) FROM JSON_TABLE(jobs.payload_json, '$.*' COLUMNS (member_number FOR ORDINALITY)) AS json_members) = 24 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.job_metadata.v1')=0 AND
        (JSON_VALUE(jobs.payload_json, '$.schema_version' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) = 1 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.v1')=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.operation_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.operation_route_digest)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_route_digest')) COLLATE utf8mb4_0900_bin) END),NEW.maintenance_route_digest)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.source_authority_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_authority_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.source_corpus_id')) COLLATE utf8mb4_0900_bin) END),NEW.source_corpus_id)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.privacy_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.privacy_scope_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.privacy_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.privacy_scope_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.tenant_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.tenant_scope_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.tenant_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.tenant_scope_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND (CAST(JSON_EXTRACT(jobs.payload_json, '$.facet_set') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.facet_set') AS JSON)) AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin) END),NEW.provider_runtime_artifact_digest)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.embedding_target_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_target_digest)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.embedding_binding_digest')) COLLATE utf8mb4_0900_bin) END),NEW.embedding_binding_digest)=0 AND (CAST(JSON_EXTRACT(jobs.payload_json, '$.target_generation') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.target_generation') AS JSON)) AND ((JSON_EXTRACT(jobs.payload_json, '$.base_generation') IS NOT NULL
        AND JSON_EXTRACT(NEW.authorization_json, '$.base_generation') IS NOT NULL AND
        (CAST(JSON_EXTRACT(jobs.payload_json, '$.base_generation') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.base_generation') AS JSON))) OR
        (JSON_EXTRACT(jobs.payload_json, '$.base_generation') IS NULL AND
        JSON_EXTRACT(NEW.authorization_json, '$.base_generation') IS NULL)) AND
        (((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND
        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NOT NULL AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END))=0) OR
        ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NULL AND
        (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END) IS NULL)) AND
        (CAST(JSON_EXTRACT(jobs.payload_json, '$.ranking_descriptor') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.ranking_descriptor') AS JSON)) AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) END),'relevance.projection.host_local.maintenance_authority_scope.v1')=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(jobs.payload_json, '$.maintenance_authority_scope_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.maintenance_authority_scope_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND (CAST(JSON_EXTRACT(jobs.payload_json, '$.payload_persisted') AS JSON) = CAST('false' AS JSON)) AND (CAST(JSON_EXTRACT(jobs.payload_json, '$.response_data_persisted') AS JSON) = CAST('false' AS JSON)) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection requires its exact live Job'; END IF;
END
/
CREATE TRIGGER relevance_projection_lifecycle_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.lifecycle_state <=> OLD.lifecycle_state) OR NOT (NEW.readiness_state <=> OLD.readiness_state) OR NOT (NEW.promotion_checkpoint_digest <=> OLD.promotion_checkpoint_digest) OR NOT (NEW.promotion_ranking_descriptor_digest <=> OLD.promotion_ranking_descriptor_digest) OR NOT (NEW.promotion_corpus_revision <=> OLD.promotion_corpus_revision) OR NOT (NEW.promotion_reserved_at <=> OLD.promotion_reserved_at) OR NOT (NEW.promoted_at <=> OLD.promoted_at) OR NOT (NEW.invalidated_at <=> OLD.invalidated_at) OR NOT (NEW.terminal_provider_outcome <=> OLD.terminal_provider_outcome) OR NOT (NEW.terminal_provider_outcome_digest <=> OLD.terminal_provider_outcome_digest)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((NEW.lifecycle_state IS NOT NULL AND OLD.lifecycle_state IS NOT NULL AND
        NEW.lifecycle_state=OLD.lifecycle_state) OR (NEW.lifecycle_state IS NULL AND OLD.lifecycle_state IS
        NULL)) AND NOT ( ( OLD.lifecycle_state = 'active' AND NEW.lifecycle_state = 'promotion_reserved' AND
        NEW.readiness_state = 'indexing' AND NEW.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promotion_ranking_descriptor_digest IS NOT NULL AND NEW.promotion_corpus_revision =
        OLD.target_corpus_revision AND NEW.promotion_reserved_at IS NOT NULL AND NEW.promoted_at IS NULL AND
        NEW.invalidated_at IS NULL AND ((NEW.terminal_provider_outcome IS NOT NULL AND
        OLD.terminal_provider_outcome IS NOT NULL AND
        NEW.terminal_provider_outcome=OLD.terminal_provider_outcome) OR (NEW.terminal_provider_outcome IS NULL
        AND OLD.terminal_provider_outcome IS NULL)) AND ((NEW.terminal_provider_outcome_digest IS NOT NULL AND
        OLD.terminal_provider_outcome_digest IS NOT NULL AND
        NEW.terminal_provider_outcome_digest=OLD.terminal_provider_outcome_digest) OR
        (NEW.terminal_provider_outcome_digest IS NULL AND OLD.terminal_provider_outcome_digest IS NULL)) AND
        OLD.inflight_operation_id IS NULL AND OLD.settled_operation_kind = 'finalize' AND OLD.coverage_state =
        'complete' AND OLD.indexed_through_revision = OLD.target_corpus_revision ) OR ( OLD.lifecycle_state =
        'promotion_reserved' AND NEW.lifecycle_state = 'promoted' AND NEW.readiness_state = 'ready' AND
        NEW.promotion_checkpoint_digest = OLD.promotion_checkpoint_digest AND
        NEW.promotion_ranking_descriptor_digest = OLD.promotion_ranking_descriptor_digest AND
        NEW.promotion_corpus_revision = OLD.promotion_corpus_revision AND
        STRCMP(NEW.promotion_reserved_at,OLD.promotion_reserved_at)=0 AND NEW.promoted_at IS NOT NULL
        AND NEW.invalidated_at IS NULL AND ((NEW.terminal_provider_outcome IS NOT NULL AND
        OLD.terminal_provider_outcome IS NOT NULL AND
        NEW.terminal_provider_outcome=OLD.terminal_provider_outcome) OR (NEW.terminal_provider_outcome IS NULL
        AND OLD.terminal_provider_outcome IS NULL)) AND ((NEW.terminal_provider_outcome_digest IS NOT NULL AND
        OLD.terminal_provider_outcome_digest IS NOT NULL AND
        NEW.terminal_provider_outcome_digest=OLD.terminal_provider_outcome_digest) OR
        (NEW.terminal_provider_outcome_digest IS NULL AND OLD.terminal_provider_outcome_digest IS NULL)) ) OR (
        OLD.lifecycle_state IN ( 'active' , 'promotion_reserved' , 'promoted' ) AND NEW.lifecycle_state =
        'invalidated' AND NEW.readiness_state = 'unavailable' AND ((NEW.promotion_checkpoint_digest IS NOT NULL
        AND OLD.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promotion_checkpoint_digest=OLD.promotion_checkpoint_digest) OR (NEW.promotion_checkpoint_digest IS
        NULL AND OLD.promotion_checkpoint_digest IS NULL)) AND ((NEW.promotion_ranking_descriptor_digest IS NOT
        NULL AND OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        NEW.promotion_ranking_descriptor_digest=OLD.promotion_ranking_descriptor_digest) OR
        (NEW.promotion_ranking_descriptor_digest IS NULL AND OLD.promotion_ranking_descriptor_digest IS NULL))
        AND ((NEW.promotion_corpus_revision IS NOT NULL AND OLD.promotion_corpus_revision IS NOT NULL AND
        NEW.promotion_corpus_revision=OLD.promotion_corpus_revision) OR (NEW.promotion_corpus_revision IS NULL
        AND OLD.promotion_corpus_revision IS NULL)) AND ((NEW.promotion_reserved_at IS NOT NULL AND
        OLD.promotion_reserved_at IS NOT NULL AND
        STRCMP(NEW.promotion_reserved_at,OLD.promotion_reserved_at)=0) OR (NEW.promotion_reserved_at
        IS NULL AND OLD.promotion_reserved_at IS NULL)) AND ((NEW.promoted_at IS NOT NULL AND OLD.promoted_at IS
        NOT NULL AND STRCMP(NEW.promoted_at,OLD.promoted_at)=0) OR (NEW.promoted_at IS NULL AND
        OLD.promoted_at IS NULL)) AND NEW.invalidated_at IS NOT NULL AND ( ( ((NEW.terminal_provider_outcome IS
        NOT NULL AND OLD.terminal_provider_outcome IS NOT NULL AND
        NEW.terminal_provider_outcome=OLD.terminal_provider_outcome) OR (NEW.terminal_provider_outcome IS NULL
        AND OLD.terminal_provider_outcome IS NULL)) AND ((NEW.terminal_provider_outcome_digest IS NOT NULL AND
        OLD.terminal_provider_outcome_digest IS NOT NULL AND
        NEW.terminal_provider_outcome_digest=OLD.terminal_provider_outcome_digest) OR
        (NEW.terminal_provider_outcome_digest IS NULL AND OLD.terminal_provider_outcome_digest IS NULL)) AND
        OLD.inflight_operation_id IS NULL ) OR ( OLD.lifecycle_state = 'active' AND OLD.inflight_operation_id IS
        NOT NULL AND OLD.terminal_provider_outcome IS NULL AND OLD.terminal_provider_outcome_digest IS NULL AND
        NEW.terminal_provider_outcome = 'not_committed' AND NEW.terminal_provider_outcome_digest IS NOT NULL ) )
        ) OR ( OLD.lifecycle_state = 'active' AND NEW.lifecycle_state = 'outcome_unknown' AND
        NEW.readiness_state = 'unavailable' AND ((NEW.promotion_checkpoint_digest IS NOT NULL AND
        OLD.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promotion_checkpoint_digest=OLD.promotion_checkpoint_digest) OR (NEW.promotion_checkpoint_digest IS
        NULL AND OLD.promotion_checkpoint_digest IS NULL)) AND ((NEW.promotion_ranking_descriptor_digest IS NOT
        NULL AND OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        NEW.promotion_ranking_descriptor_digest=OLD.promotion_ranking_descriptor_digest) OR
        (NEW.promotion_ranking_descriptor_digest IS NULL AND OLD.promotion_ranking_descriptor_digest IS NULL))
        AND ((NEW.promotion_corpus_revision IS NOT NULL AND OLD.promotion_corpus_revision IS NOT NULL AND
        NEW.promotion_corpus_revision=OLD.promotion_corpus_revision) OR (NEW.promotion_corpus_revision IS NULL
        AND OLD.promotion_corpus_revision IS NULL)) AND ((NEW.promotion_reserved_at IS NOT NULL AND
        OLD.promotion_reserved_at IS NOT NULL AND
        STRCMP(NEW.promotion_reserved_at,OLD.promotion_reserved_at)=0) OR (NEW.promotion_reserved_at
        IS NULL AND OLD.promotion_reserved_at IS NULL)) AND ((NEW.promoted_at IS NOT NULL AND OLD.promoted_at IS
        NOT NULL AND STRCMP(NEW.promoted_at,OLD.promoted_at)=0) OR (NEW.promoted_at IS NULL AND
        OLD.promoted_at IS NULL)) AND NEW.invalidated_at IS NULL AND OLD.inflight_operation_id IS NOT NULL AND
        OLD.terminal_provider_outcome IS NULL AND OLD.terminal_provider_outcome_digest IS NULL AND
        NEW.terminal_provider_outcome = 'outcome_unknown' AND NEW.terminal_provider_outcome_digest IS NOT NULL )
        )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='invalid host relevance projection lifecycle transition'; END IF;
END
/
CREATE TRIGGER relevance_projection_lifecycle_only_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.readiness_state <=> OLD.readiness_state) OR NOT (NEW.promotion_checkpoint_digest <=> OLD.promotion_checkpoint_digest) OR NOT (NEW.promotion_ranking_descriptor_digest <=> OLD.promotion_ranking_descriptor_digest) OR NOT (NEW.promotion_corpus_revision <=> OLD.promotion_corpus_revision) OR NOT (NEW.promotion_reserved_at <=> OLD.promotion_reserved_at) OR NOT (NEW.promoted_at <=> OLD.promoted_at) OR NOT (NEW.invalidated_at <=> OLD.invalidated_at) OR NOT (NEW.terminal_provider_outcome <=> OLD.terminal_provider_outcome) OR NOT (NEW.terminal_provider_outcome_digest <=> OLD.terminal_provider_outcome_digest)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NEW.lifecycle_state = OLD.lifecycle_state AND ( NOT ((NEW.readiness_state IS NOT NULL AND
        OLD.readiness_state IS NOT NULL AND NEW.readiness_state=OLD.readiness_state) OR (NEW.readiness_state IS
        NULL AND OLD.readiness_state IS NULL)) OR NOT ((NEW.promotion_checkpoint_digest IS NOT NULL AND
        OLD.promotion_checkpoint_digest IS NOT NULL AND
        NEW.promotion_checkpoint_digest=OLD.promotion_checkpoint_digest) OR (NEW.promotion_checkpoint_digest IS
        NULL AND OLD.promotion_checkpoint_digest IS NULL)) OR NOT ((NEW.promotion_ranking_descriptor_digest IS
        NOT NULL AND OLD.promotion_ranking_descriptor_digest IS NOT NULL AND
        NEW.promotion_ranking_descriptor_digest=OLD.promotion_ranking_descriptor_digest) OR
        (NEW.promotion_ranking_descriptor_digest IS NULL AND OLD.promotion_ranking_descriptor_digest IS NULL)) OR
        NOT ((NEW.promotion_corpus_revision IS NOT NULL AND OLD.promotion_corpus_revision IS NOT NULL AND
        NEW.promotion_corpus_revision=OLD.promotion_corpus_revision) OR (NEW.promotion_corpus_revision IS NULL
        AND OLD.promotion_corpus_revision IS NULL)) OR NOT ((NEW.promotion_reserved_at IS NOT NULL AND
        OLD.promotion_reserved_at IS NOT NULL AND
        STRCMP(NEW.promotion_reserved_at,OLD.promotion_reserved_at)=0) OR (NEW.promotion_reserved_at
        IS NULL AND OLD.promotion_reserved_at IS NULL)) OR NOT ((NEW.promoted_at IS NOT NULL AND OLD.promoted_at
        IS NOT NULL AND STRCMP(NEW.promoted_at,OLD.promoted_at)=0) OR (NEW.promoted_at IS NULL AND
        OLD.promoted_at IS NULL)) OR NOT ((NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND
        STRCMP(NEW.invalidated_at,OLD.invalidated_at)=0) OR (NEW.invalidated_at IS NULL AND
        OLD.invalidated_at IS NULL)) OR NOT ((NEW.terminal_provider_outcome IS NOT NULL AND
        OLD.terminal_provider_outcome IS NOT NULL AND
        NEW.terminal_provider_outcome=OLD.terminal_provider_outcome) OR (NEW.terminal_provider_outcome IS NULL
        AND OLD.terminal_provider_outcome IS NULL)) OR NOT ((NEW.terminal_provider_outcome_digest IS NOT NULL AND
        OLD.terminal_provider_outcome_digest IS NOT NULL AND
        NEW.terminal_provider_outcome_digest=OLD.terminal_provider_outcome_digest) OR
        (NEW.terminal_provider_outcome_digest IS NULL AND OLD.terminal_provider_outcome_digest IS NULL)) ) AND
        NEW.target_revision = OLD.target_revision AND NEW.checkpoint_revision = OLD.checkpoint_revision));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection lifecycle proof is write-once'; END IF;
END
/
CREATE TRIGGER relevance_projection_no_delete BEFORE DELETE ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='host relevance projection coordination is durable';
END
/
CREATE TRIGGER relevance_projection_operation_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
guard_block: BEGIN
DECLARE valid BIGINT;

    IF TRUE AND NOT (NOT (NEW.inflight_operation_id <=> OLD.inflight_operation_id) OR NOT (NEW.inflight_operation_kind <=> OLD.inflight_operation_kind) OR NOT (NEW.inflight_opening_acquisition_generation <=> OLD.inflight_opening_acquisition_generation) OR NOT (NEW.inflight_opening_checkpoint_revision <=> OLD.inflight_opening_checkpoint_revision) OR NOT (NEW.inflight_opening_target_revision <=> OLD.inflight_opening_target_revision) OR NOT (NEW.inflight_target_generation_digest <=> OLD.inflight_target_generation_digest) OR NOT (NEW.inflight_base_generation_digest <=> OLD.inflight_base_generation_digest) OR NOT (NEW.inflight_target_corpus_revision <=> OLD.inflight_target_corpus_revision) OR NOT (NEW.inflight_from_revision <=> OLD.inflight_from_revision) OR NOT (NEW.inflight_through_revision <=> OLD.inflight_through_revision) OR NOT (NEW.inflight_batch_digest <=> OLD.inflight_batch_digest) OR NOT (NEW.inflight_opened_at <=> OLD.inflight_opened_at)) THEN LEAVE guard_block; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ( ( OLD.inflight_operation_id IS NULL AND NEW.inflight_operation_id IS NOT NULL AND
        OLD.lifecycle_state = 'active' AND NEW.lifecycle_state = OLD.lifecycle_state AND
        NEW.acquisition_generation = OLD.acquisition_generation AND NEW.checkpoint_revision =
        OLD.checkpoint_revision AND NEW.target_revision = OLD.target_revision AND NEW.target_corpus_revision =
        OLD.target_corpus_revision AND NEW.indexed_through_revision = OLD.indexed_through_revision AND
        ((NEW.settled_operation_id IS NOT NULL AND OLD.settled_operation_id IS NOT NULL AND
        STRCMP(NEW.settled_operation_id,OLD.settled_operation_id)=0) OR (NEW.settled_operation_id IS
        NULL AND OLD.settled_operation_id IS NULL)) AND NEW.promotion_checkpoint_digest IS NULL AND
        NEW.inflight_opening_acquisition_generation = OLD.acquisition_generation AND
        NEW.inflight_opening_checkpoint_revision = OLD.checkpoint_revision AND
        NEW.inflight_opening_target_revision = OLD.target_revision AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id
        = OLD.job_id AND STRCMP(jobs.job_type,'relevance.projection.host_local.v1')=0 AND jobs.state
        IN ( 'queued' , 'running' ) ) ) OR ( OLD.inflight_operation_id IS NOT NULL AND NEW.inflight_operation_id
        IS NULL AND OLD.lifecycle_state = 'active' AND NEW.lifecycle_state = OLD.lifecycle_state AND
        NEW.acquisition_generation = OLD.acquisition_generation AND NEW.checkpoint_revision =
        OLD.checkpoint_revision + 1 AND NEW.target_revision = OLD.target_revision AND
        NEW.target_corpus_revision = OLD.target_corpus_revision AND
        STRCMP(NEW.settled_operation_id,OLD.inflight_operation_id)=0 AND NEW.settled_operation_kind =
        OLD.inflight_operation_kind AND ((NEW.settled_batch_digest IS NOT NULL AND OLD.inflight_batch_digest IS
        NOT NULL AND NEW.settled_batch_digest=OLD.inflight_batch_digest) OR (NEW.settled_batch_digest IS NULL
        AND OLD.inflight_batch_digest IS NULL)) AND NEW.provider_receipt_digest IS NOT NULL ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='invalid host relevance projection operation transition'; END IF;
END
/
CREATE TRIGGER relevance_projection_target_guard BEFORE UPDATE ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    
IF NOT (NEW.target_revision <=> OLD.target_revision) OR NOT (NEW.target_corpus_revision <=> OLD.target_corpus_revision) OR NOT (NEW.coverage_state <=> OLD.coverage_state) OR NOT (NEW.readiness_state <=> OLD.readiness_state) THEN
SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT ((NEW.target_revision IS NOT NULL AND OLD.target_revision IS NOT NULL AND
        NEW.target_revision=OLD.target_revision) OR (NEW.target_revision IS NULL AND OLD.target_revision IS
        NULL)) AND NOT ( OLD.lifecycle_state = 'active' AND NEW.lifecycle_state = OLD.lifecycle_state AND
        NEW.target_revision = OLD.target_revision + 1 AND NEW.target_corpus_revision >
        OLD.target_corpus_revision AND NEW.checkpoint_revision = OLD.checkpoint_revision AND
        NEW.indexed_through_revision = OLD.indexed_through_revision AND ((NEW.settled_operation_id IS NOT NULL
        AND OLD.settled_operation_id IS NOT NULL AND
        STRCMP(NEW.settled_operation_id,OLD.settled_operation_id)=0) OR (NEW.settled_operation_id IS
        NULL AND OLD.settled_operation_id IS NULL)) AND ((NEW.inflight_operation_id IS NOT NULL AND
        OLD.inflight_operation_id IS NOT NULL AND
        STRCMP(NEW.inflight_operation_id,OLD.inflight_operation_id)=0) OR (NEW.inflight_operation_id
        IS NULL AND OLD.inflight_operation_id IS NULL)) AND NEW.promotion_checkpoint_digest IS NULL AND
        NEW.promoted_at IS NULL AND NEW.invalidated_at IS NULL AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id =
        OLD.job_id AND STRCMP(jobs.job_type,'relevance.projection.host_local.v1')=0 AND jobs.state IN
        ( 'queued' , 'running' ) ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='invalid host relevance projection target transition'; END IF;
END IF;
END
/
CREATE TRIGGER relevance_projection_abandonment_fact_guard BEFORE INSERT ON relevance_host_projection_abandonments FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((NOT EXISTS ( SELECT 1 FROM events JOIN relevance_host_projection_coordination coordination ON
        coordination.job_id = NEW.job_id WHERE events.id = NEW.event_id AND events.event_type =
        'kernel.relevance.projection.abandoned' AND events.source = 'kernel.relevance.projection_maintenance' AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END),NEW.job_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.authorization_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.authorization_digest')) COLLATE utf8mb4_0900_bin) END),coordination.authorization_digest)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END),coordination.inflight_operation_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.target_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.target_generation_digest')) COLLATE utf8mb4_0900_bin) END),coordination.target_generation_digest)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.request_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.request_digest')) COLLATE utf8mb4_0900_bin) END),NEW.request_digest)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.provider_receipt_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.provider_receipt_digest')) COLLATE utf8mb4_0900_bin) END),NEW.provider_receipt_digest)=0 AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.provider_runtime_artifact_digest')) COLLATE utf8mb4_0900_bin) END),NEW.provider_runtime_artifact_digest)=0
        AND coordination.lifecycle_state = 'outcome_unknown' )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='index abandonment requires the exact canonical fact'; END IF;
END
/
CREATE TRIGGER relevance_projection_abandonment_immutable BEFORE UPDATE ON relevance_host_projection_abandonments FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='index abandonment is immutable';
END
/
CREATE TRIGGER relevance_projection_abandonment_no_delete BEFORE DELETE ON relevance_host_projection_abandonments FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='index abandonment is retained';
END
/
