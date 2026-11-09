-- Retain exact sealed raster evidence, never raster bytes. Existing text identities stay unchanged.
ALTER TABLE relevance_vector_artifacts ADD material_evidence_digest VARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8
    CHECK (material_evidence_digest IS NULL OR (DATALENGTH(material_evidence_digest)=71
        AND LEFT(material_evidence_digest,7)='sha256:' AND SUBSTRING(material_evidence_digest,8,64) NOT LIKE '%[^0-9a-f]%'))
/
CREATE TRIGGER relevance_artifact_material ON relevance_vector_artifacts AFTER INSERT AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n WHERE NOT EXISTS (SELECT 1 FROM relevance_vector_facets f JOIN relevance_vector_spaces s ON s.space_digest=n.space_digest
    WHERE f.facet_digest=n.facet_digest AND (
        (n.material_evidence_digest IS NULL AND (n.source_kind='record' OR f.facet_id='message.text'))
        OR (n.material_evidence_digest IS NOT NULL AND n.source_kind='message' AND f.facet_id<>'message.text'
            AND s.space_schema_id='model.embed.multimodal.vector_space.v1'
            AND s.pairing_text_text=1 AND s.pairing_text_raster=1))))
        THROW 50024,'Vector material binding differs',1;
END
/
CREATE TRIGGER relevance_raster_terms ON relevance_artifact_terms AFTER INSERT AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n JOIN relevance_vector_artifacts a ON a.artifact_digest=n.artifact_digest
        WHERE a.material_evidence_digest IS NOT NULL) THROW 50024,'Raster lexical terms are unavailable',1;
END
/
CREATE OR ALTER VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data,f.facet_id,a.facet_digest,a.material_evidence_digest
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
/
