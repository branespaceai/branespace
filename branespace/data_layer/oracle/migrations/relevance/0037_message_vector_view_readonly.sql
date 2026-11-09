-- Preserve the applied raster migration; restore the read-only projection contract.
CREATE OR REPLACE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data,CAST(f.facet_id AS VARCHAR2(255 CHAR)) AS facet_id,a.facet_digest,a.material_evidence_digest
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_vector_facets f ON f.facet_digest=a.facet_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
WITH READ ONLY
/
