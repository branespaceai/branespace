-- Physical message embeddings belong to an explicitly configured semantic space.
ALTER TABLE relevance_vector_artifacts ADD CONSTRAINT relevance_artifact_space_key UNIQUE(artifact_digest,space_digest)
/
CREATE TABLE message_embedding_spaces (
    space_digest VARCHAR2(71 CHAR) PRIMARY KEY REFERENCES relevance_vector_spaces(space_digest),
    table_name VARCHAR2(128 CHAR) NOT NULL UNIQUE,
    runtime_user VARCHAR2(128 CHAR) NOT NULL,
    setup_event_id VARCHAR2(36 CHAR) NOT NULL REFERENCES events(id),
    ready_event_id VARCHAR2(36 CHAR) REFERENCES events(id),
    setup_phase VARCHAR2(18 CHAR) DEFAULT 'requested' NOT NULL
        CHECK(setup_phase IN ('requested','creating_table','table_created','granting','granted','creating_index','indexed','ready')),
    CHECK((setup_phase='ready' AND ready_event_id IS NOT NULL) OR (setup_phase<>'ready' AND ready_event_id IS NULL))
)
/
CREATE TABLE message_embedding_slot_upgrades (
    origin_job_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES relevance_native_vector_slots(origin_job_id),
    space_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES message_embedding_spaces(space_digest)
)
/
CREATE VIEW message_embedding_indexes BEQUEATH DEFINER AS
SELECT space_digest, DBMS_METADATA.GET_DDL('VECTOR_INDEX',table_name||'_A') AS definition
FROM message_embedding_spaces WHERE ready_event_id IS NOT NULL
WITH READ ONLY
/
BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE relevance_vector_payloads MODIFY (vector_data NULL)';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_message_vectors COMPILE';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_record_vectors COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_payload_immutable COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_payload_dimensions COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_DE79D1CA2BE5 COMPILE';
END;
/
CREATE OR REPLACE TRIGGER relevance_payload_dimensions BEFORE INSERT ON relevance_vector_payloads FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    SELECT COUNT(*) INTO matched FROM relevance_vector_artifacts a
    JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest
    LEFT JOIN message_embedding_spaces e ON e.space_digest=s.space_digest AND e.ready_event_id IS NOT NULL
    WHERE a.artifact_digest=:NEW.artifact_digest AND (
        (DBMS_LOB.GETLENGTH(:NEW.vector_data)=s.dimensions*4 AND (a.source_kind<>'message' OR e.space_digest IS NULL))
        OR (:NEW.vector_data IS NULL AND a.source_kind='message' AND e.space_digest IS NOT NULL));
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector representation differs from its space'); END IF;
END;
/
CREATE OR REPLACE TRIGGER relevance_payload_immutable BEFORE UPDATE ON relevance_vector_payloads FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    IF SYS_CONTEXT('USERENV','SESSION_USER')<>SYS_CONTEXT('USERENV','CURRENT_SCHEMA')
       OR UPDATING('ARTIFACT_DIGEST') OR UPDATING('VERSION_ID') OR UPDATING('CONTENT_OBJECT_ID')
       OR :OLD.vector_data IS NULL OR :NEW.vector_data IS NOT NULL THEN
        RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable');
    END IF;
    SELECT COUNT(*) INTO matched FROM relevance_vector_artifacts a JOIN message_embedding_spaces e ON e.space_digest=a.space_digest
    WHERE a.artifact_digest=:OLD.artifact_digest AND a.source_kind='message' AND e.ready_event_id IS NULL;
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'A pending vector storage conversion is required'); END IF;
END;
/
CREATE OR REPLACE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data,CAST(f.facet_id AS VARCHAR2(255 CHAR)) AS facet_id,
    a.facet_digest,a.material_evidence_digest,a.artifact_digest
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
WITH READ ONLY
/
CREATE TRIGGER ORACLE_CHANGED_F42D4AB21A6F BEFORE INSERT OR UPDATE OR DELETE ON MESSAGE_EMBEDDING_SLOT_UPGRADES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_254F270DFE45 BEFORE INSERT OR UPDATE OR DELETE ON MESSAGE_EMBEDDING_SPACES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
