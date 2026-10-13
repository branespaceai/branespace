CREATE TRIGGER relevance_projection_source_guard_insert AFTER INSERT ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
    DECLARE valid BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance writer is unavailable'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination predecessor WHERE
        STRCMP(predecessor.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(predecessor.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(predecessor.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(predecessor.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(predecessor.provider_id,NEW.provider_id)=0 AND
        STRCMP(predecessor.provider_plugin_id,NEW.provider_plugin_id)=0 AND predecessor.target_generation >=
        NEW.target_generation AND predecessor.coordination_sequence < NEW.coordination_sequence ) OR NOT ( (
        (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation')) COLLATE utf8mb4_0900_bin)) END) = 'null' AND
        (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)) END) = 'null'
        AND (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.base_generation_digest')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.base_generation_digest')) COLLATE utf8mb4_0900_bin)) END) = 'null' ) OR ( (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation')) COLLATE utf8mb4_0900_bin)) END) = 'object' AND (SELECT COUNT(*) FROM JSON_TABLE(NEW.authorization_json,
        '$.base_generation.*' COLUMNS (member_number FOR ORDINALITY)) AS base_members) = 11 AND
        (CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)) END) =
        'string' AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.base_generation_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation_digest')) COLLATE utf8mb4_0900_bin) END))=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.target_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND (JSON_VALUE(NEW.authorization_json, '$.base_generation.generation' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) < NEW.target_generation AND (JSON_VALUE(NEW.authorization_json, '$.base_generation.indexed_through_revision' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) <=
        NEW.target_corpus_revision AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination base
        WHERE STRCMP(base.job_id,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.job_id')) COLLATE utf8mb4_0900_bin) END))=0 AND base.lifecycle_state = 'promoted' AND
        base.readiness_state = 'ready' AND base.coverage_state = 'complete' AND base.inflight_operation_id IS NULL
        AND STRCMP(base.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(base.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(base.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(base.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(base.provider_id,NEW.provider_id)=0 AND
        STRCMP(base.provider_plugin_id,NEW.provider_plugin_id)=0 AND
        (CAST(JSON_EXTRACT(base.authorization_json, '$.facet_set') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.facet_set') AS JSON)) AND
        STRCMP(base.maintenance_route_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.maintenance_route_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.maintenance_route_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(base.authorization_json, '$.target_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(base.authorization_json, '$.target_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.projection_space_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND NOT EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE
        abandoned.job_id = base.job_id ) AND base.target_generation = (JSON_VALUE(NEW.authorization_json, '$.base_generation.generation' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) AND
        STRCMP(base.target_generation_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.target_generation_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.target_generation_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(base.promotion_ranking_descriptor_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.ranking_descriptor_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.ranking_descriptor_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(base.promotion_checkpoint_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.checkpoint_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.checkpoint_digest')) COLLATE utf8mb4_0900_bin) END))=0 AND base.indexed_through_revision =
        (JSON_VALUE(NEW.authorization_json, '$.base_generation.indexed_through_revision' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR)) AND
        STRCMP(base.provider_receipt_digest,(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.provider_receipt_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.base_generation.provider_receipt_digest')) COLLATE utf8mb4_0900_bin) END))=0 ) ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Invalid relevance generation or base'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination frozen WHERE frozen.lifecycle_state =
        'outcome_unknown' AND STRCMP(frozen.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(frozen.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(frozen.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(frozen.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND NOT
        EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE abandoned.job_id =
        frozen.job_id ) )));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Uncertain index still blocks its source'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        STRCMP(other.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(other.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        ((NEW.lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND other.lifecycle_state IN ( 'active'
        , 'promotion_reserved' )) OR (NEW.lifecycle_state= 'promoted' AND other.lifecycle_state= 'promoted'
        )))<=1;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance source already has a build or promoted generation'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        STRCMP(other.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(other.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(other.provider_id,NEW.provider_id)=0 AND
        STRCMP(other.provider_plugin_id,NEW.provider_plugin_id)=0 AND
        other.target_generation=NEW.target_generation)=1;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance source generation already exists'; END IF;

END
/
CREATE TRIGGER relevance_projection_source_guard_update AFTER UPDATE ON relevance_host_projection_coordination FOR EACH ROW
BEGIN
    DECLARE valid BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance writer is unavailable'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        STRCMP(other.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(other.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        ((NEW.lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND other.lifecycle_state IN ( 'active'
        , 'promotion_reserved' )) OR (NEW.lifecycle_state= 'promoted' AND other.lifecycle_state= 'promoted'
        )))<=1;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance source already has a build or promoted generation'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT COUNT(*) FROM relevance_host_projection_coordination other WHERE
        STRCMP(other.source_authority_id,NEW.source_authority_id)=0 AND
        STRCMP(other.source_corpus_id,NEW.source_corpus_id)=0 AND
        STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(other.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END))=0 AND
        STRCMP(other.provider_id,NEW.provider_id)=0 AND
        STRCMP(other.provider_plugin_id,NEW.provider_plugin_id)=0 AND
        other.target_generation=NEW.target_generation)=1;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Relevance source generation already exists'; END IF;

END
/
