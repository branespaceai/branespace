-- Retain exact sealed raster evidence, never raster bytes. Existing text identities stay unchanged.
ALTER TABLE relevance_vector_artifacts ADD COLUMN material_evidence_digest TEXT
    CHECK (material_evidence_digest IS NULL OR material_evidence_digest ~ '^sha256:[0-9a-f]{64}$');
CREATE FUNCTION relevance_artifact_material_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM relevance_vector_facets f JOIN relevance_vector_spaces s ON s.space_digest=NEW.space_digest
    WHERE f.facet_digest=NEW.facet_digest AND (
        (NEW.material_evidence_digest IS NULL AND (NEW.source_kind='record' OR f.facet_id='message.text'))
        OR (NEW.material_evidence_digest IS NOT NULL AND NEW.source_kind='message' AND f.facet_id<>'message.text'
            AND s.space_schema_id='model.embed.multimodal.vector_space.v1'
            AND s.pairing_text_text=1 AND s.pairing_text_raster=1))) THEN RAISE EXCEPTION 'Vector material binding differs'; END IF;
    RETURN NEW;
END; $$;
CREATE TRIGGER relevance_artifact_material BEFORE INSERT ON relevance_vector_artifacts
FOR EACH ROW EXECUTE FUNCTION relevance_artifact_material_guard();
CREATE FUNCTION relevance_raster_terms_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM relevance_vector_artifacts a WHERE a.artifact_digest=NEW.artifact_digest AND a.material_evidence_digest IS NOT NULL) THEN RAISE EXCEPTION 'Raster lexical terms are unavailable'; END IF;
    RETURN NEW;
END; $$;
CREATE TRIGGER relevance_raster_terms BEFORE INSERT ON relevance_artifact_terms
FOR EACH ROW EXECUTE FUNCTION relevance_raster_terms_guard();
CREATE OR REPLACE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data,f.facet_id,a.facet_digest,a.material_evidence_digest
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message';
