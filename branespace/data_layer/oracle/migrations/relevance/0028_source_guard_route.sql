-- Bound existing source integrity guards by their exact derived coordinate.
-- Full source, provider, generation and base proofs remain unchanged.
CREATE OR REPLACE TRIGGER relevance_projection_source_guard
FOR INSERT OR UPDATE OF lifecycle_state ON relevance_host_projection_coordination
COMPOUND TRIGGER
    TYPE identity_list IS TABLE OF VARCHAR2(36 BYTE) INDEX BY PLS_INTEGER;
    inserted identity_list;
    changed identity_list;
    insert_count PLS_INTEGER:=0;
    change_count PLS_INTEGER:=0;
    BEFORE STATEMENT IS
    BEGIN
        UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Relevance writer is unavailable'); END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        change_count:=change_count+1;
        changed(change_count):=:NEW.job_id;
        IF INSERTING THEN
            insert_count:=insert_count+1;
            inserted(insert_count):=:NEW.job_id;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        candidate relevance_host_projection_coordination%ROWTYPE;
        identity_value VARCHAR2(36 BYTE);
        valid NUMBER;
    BEGIN
        FOR item IN 1..insert_count LOOP
            identity_value:=inserted(item);
            SELECT * INTO candidate FROM relevance_host_projection_coordination WHERE job_id=identity_value;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination predecessor WHERE
        predecessor.source_coordinate_key=candidate.source_coordinate_key AND
        DBMS_LOB.COMPARE(predecessor.source_authority_id,candidate.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(predecessor.source_corpus_id,candidate.source_corpus_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(predecessor.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(predecessor.provider_id,candidate.provider_id)=0 AND
        DBMS_LOB.COMPARE(predecessor.provider_plugin_id,candidate.provider_plugin_id)=0 AND predecessor.target_generation >=
        candidate.target_generation AND predecessor.coordination_sequence < candidate.coordination_sequence ) OR NOT ( (
        JSON_VALUE(candidate.authorization_json, '$.base_generation.type()' RETURNING VARCHAR2(16)) = 'null' AND
        JSON_VALUE(candidate.authorization_json, '$.base_generation_digest.type()' RETURNING VARCHAR2(16)) = 'null'
        AND JSON_VALUE(candidate.authorization_json, '$.target_generation.base_generation_digest.type()' RETURNING
        VARCHAR2(16)) = 'null' ) OR ( JSON_VALUE(candidate.authorization_json, '$.base_generation.type()' RETURNING
        VARCHAR2(16)) = 'object' AND (SELECT COUNT(*) FROM JSON_TABLE(candidate.authorization_json,
        '$.base_generation.*' COLUMNS (member_number FOR ORDINALITY))) = 11 AND
        JSON_VALUE(candidate.authorization_json, '$.base_generation_digest.type()' RETURNING VARCHAR2(16)) =
        'string' AND DBMS_LOB.COMPARE(JSON_VALUE(candidate.authorization_json,
        '$.target_generation.base_generation_digest.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.base_generation_digest.stringOnly()' RETURNING CLOB))=0
        AND DBMS_LOB.COMPARE(JSON_VALUE(candidate.authorization_json,
        '$.base_generation.projection_space_digest.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.target_generation.projection_space_digest.stringOnly()'
        RETURNING CLOB))=0 AND JSON_VALUE(candidate.authorization_json, '$.base_generation.generation.numberOnly()'
        RETURNING NUMBER) < candidate.target_generation AND JSON_VALUE(candidate.authorization_json,
        '$.base_generation.indexed_through_revision.numberOnly()' RETURNING NUMBER) <=
        candidate.target_corpus_revision AND EXISTS ( SELECT 1 FROM relevance_host_projection_coordination base
        WHERE base.source_coordinate_key=candidate.source_coordinate_key AND
        DBMS_LOB.COMPARE(base.job_id,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.job_id.stringOnly()' RETURNING CLOB))=0 AND base.lifecycle_state = 'promoted' AND
        base.readiness_state = 'ready' AND base.coverage_state = 'complete' AND base.inflight_operation_id IS NULL
        AND DBMS_LOB.COMPARE(base.source_authority_id,candidate.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(base.source_corpus_id,candidate.source_corpus_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(base.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(base.provider_id,candidate.provider_id)=0 AND
        DBMS_LOB.COMPARE(base.provider_plugin_id,candidate.provider_plugin_id)=0 AND
        JSON_EQUAL(JSON_QUERY(base.authorization_json, '$.facet_set' RETURNING CLOB WITH
        WRAPPER),JSON_QUERY(candidate.authorization_json, '$.facet_set' RETURNING CLOB WITH WRAPPER)) AND
        DBMS_LOB.COMPARE(base.maintenance_route_digest,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.maintenance_route_digest.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(base.authorization_json,
        '$.target_generation.projection_space_digest.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.base_generation.projection_space_digest.stringOnly()'
        RETURNING CLOB))=0 AND NOT EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE
        abandoned.job_id = base.job_id ) AND base.target_generation = JSON_VALUE(candidate.authorization_json,
        '$.base_generation.generation.numberOnly()' RETURNING NUMBER) AND
        DBMS_LOB.COMPARE(base.target_generation_digest,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.target_generation_digest.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(base.promotion_ranking_descriptor_digest,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.ranking_descriptor_digest.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(base.promotion_checkpoint_digest,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.checkpoint_digest.stringOnly()' RETURNING CLOB))=0 AND base.indexed_through_revision =
        JSON_VALUE(candidate.authorization_json, '$.base_generation.indexed_through_revision.numberOnly()'
        RETURNING NUMBER) AND
        DBMS_LOB.COMPARE(base.provider_receipt_digest,JSON_VALUE(candidate.authorization_json,
        '$.base_generation.provider_receipt_digest.stringOnly()' RETURNING CLOB))=0 ) ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Invalid relevance generation or base'); END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        NOT ((EXISTS ( SELECT 1 FROM relevance_host_projection_coordination frozen WHERE
        frozen.source_coordinate_key=candidate.source_coordinate_key AND frozen.lifecycle_state =
        'outcome_unknown' AND DBMS_LOB.COMPARE(frozen.source_authority_id,candidate.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(frozen.source_corpus_id,candidate.source_corpus_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(frozen.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND NOT
        EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE abandoned.job_id =
        frozen.job_id ) )));
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Uncertain index still blocks its source'); END IF;
        END LOOP;
        FOR item IN 1..change_count LOOP
            identity_value:=changed(item);
            SELECT * INTO candidate FROM relevance_host_projection_coordination WHERE job_id=identity_value;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT /*+ INDEX(other relevance_projection_source_idx) */ COUNT(*)
        FROM relevance_host_projection_coordination other WHERE
        other.source_coordinate_key=candidate.source_coordinate_key AND
        DBMS_LOB.COMPARE(other.source_authority_id,candidate.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(other.source_corpus_id,candidate.source_corpus_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(other.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND
        ((candidate.lifecycle_state IN ( 'active' , 'promotion_reserved' ) AND other.lifecycle_state IN ( 'active'
        , 'promotion_reserved' )) OR (candidate.lifecycle_state= 'promoted' AND other.lifecycle_state= 'promoted'
        )))<=1;
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Relevance source already has a build or promoted generation'); END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        (SELECT /*+ INDEX(other relevance_projection_source_idx) */ COUNT(*)
        FROM relevance_host_projection_coordination other WHERE
        other.source_coordinate_key=candidate.source_coordinate_key AND
        DBMS_LOB.COMPARE(other.source_authority_id,candidate.source_authority_id)=0 AND
        DBMS_LOB.COMPARE(other.source_corpus_id,candidate.source_corpus_id)=0 AND
        DBMS_LOB.COMPARE(JSON_VALUE(other.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING
        CLOB),JSON_VALUE(candidate.authorization_json, '$.source_plugin_id.stringOnly()' RETURNING CLOB))=0 AND
        DBMS_LOB.COMPARE(other.provider_id,candidate.provider_id)=0 AND
        DBMS_LOB.COMPARE(other.provider_plugin_id,candidate.provider_plugin_id)=0 AND
        other.target_generation=candidate.target_generation)=1;
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20030,'Relevance source generation already exists'); END IF;
        END LOOP;
    END AFTER STATEMENT;
END;
/

CREATE INDEX relevance_projection_route_idx ON relevance_host_projection_coordination
    (maintenance_route_digest,lifecycle_state,target_generation,job_id)
/
