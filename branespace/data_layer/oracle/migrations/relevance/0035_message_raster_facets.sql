-- Retain exact sealed raster evidence, never raster bytes. Existing text identities stay unchanged.
BEGIN
    EXECUTE IMMEDIATE q'~ALTER TABLE relevance_vector_artifacts ADD material_evidence_digest VARCHAR2(71 CHAR)
        CHECK (material_evidence_digest IS NULL OR REGEXP_LIKE(material_evidence_digest,'^sha256:[0-9a-f]{64}$','c'))~';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_artifact_immutable COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_artifact_source_guard COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_72DDFF5BEB95 COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_payload_dimensions COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_change_scope COMPILE';
    EXECUTE IMMEDIATE 'ALTER TRIGGER relevance_membership_scope COMPILE';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_message_lexical_terms COMPILE';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_message_vectors COMPILE';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_record_lexical_terms COMPILE';
    EXECUTE IMMEDIATE 'ALTER VIEW relevance_record_vectors COMPILE';
END;
/
CREATE TRIGGER relevance_artifact_material BEFORE INSERT ON relevance_vector_artifacts FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    SELECT COUNT(*) INTO matched FROM relevance_vector_facets f JOIN relevance_vector_spaces s ON s.space_digest=:NEW.space_digest
    WHERE f.facet_digest=:NEW.facet_digest AND (
        (:NEW.material_evidence_digest IS NULL AND (:NEW.source_kind='record' OR DBMS_LOB.COMPARE(f.facet_id,'message.text')=0))
        OR (:NEW.material_evidence_digest IS NOT NULL AND :NEW.source_kind='message' AND DBMS_LOB.COMPARE(f.facet_id,'message.text')<>0
            AND s.space_schema_id='model.embed.multimodal.vector_space.v1'
            AND s.pairing_text_text=1 AND s.pairing_text_raster=1));
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector material binding differs'); END IF;
END;
/
CREATE TRIGGER relevance_raster_terms BEFORE INSERT ON relevance_artifact_terms FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    SELECT COUNT(*) INTO matched FROM relevance_vector_artifacts a WHERE a.artifact_digest=:NEW.artifact_digest AND a.material_evidence_digest IS NOT NULL;
    IF matched<>0 THEN RAISE_APPLICATION_ERROR(-20024,'Raster lexical terms are unavailable'); END IF;
END;
/
CREATE OR REPLACE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data,CAST(f.facet_id AS VARCHAR2(255 CHAR)) AS facet_id,a.facet_digest,a.material_evidence_digest
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
/
