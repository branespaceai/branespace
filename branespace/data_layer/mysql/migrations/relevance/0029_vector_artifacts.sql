-- Unreleased v1 requires an empty vector projection; no importer rewrites existing history.
CREATE TABLE vector_contract_cutover_guard (existing_rows BIGINT NOT NULL CHECK(existing_rows=0))
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_message_vectors
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_record_vectors
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_projection_generations
/
DROP TABLE vector_contract_cutover_guard
/
DROP TABLE relevance_message_lexical_terms
/
DROP TABLE relevance_record_lexical_terms
/
DROP TABLE relevance_message_vectors
/
DROP TABLE relevance_record_vectors
/
CREATE TABLE relevance_artifact_scopes (
scope_digest VARCHAR(71) PRIMARY KEY,
maintenance_route_digest VARCHAR(71) NOT NULL,
projection_space_digest VARCHAR(71) NOT NULL,
UNIQUE(maintenance_route_digest,projection_space_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_artifact_generations (
job_id VARCHAR(36) PRIMARY KEY,
scope_digest VARCHAR(71) NOT NULL,
lineage_id VARCHAR(36) NOT NULL,
epoch BIGINT NOT NULL CHECK(epoch>0),
base_job_id VARCHAR(36),
base_epoch BIGINT,
published_epoch BIGINT,
member_count BIGINT NOT NULL CHECK(member_count>=0),
retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN(0,1)),
UNIQUE(lineage_id,epoch),
FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
FOREIGN KEY(scope_digest) REFERENCES relevance_artifact_scopes(scope_digest),
FOREIGN KEY(lineage_id) REFERENCES relevance_host_projection_coordination(job_id),
FOREIGN KEY(base_job_id) REFERENCES relevance_artifact_generations(job_id),
CHECK(base_epoch IS NULL OR base_job_id IS NOT NULL),
CHECK(published_epoch IS NULL OR published_epoch=epoch)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_base_inheritances (
job_id VARCHAR(36) PRIMARY KEY,
operation_id VARCHAR(36) NOT NULL,
operation_digest VARCHAR(71) NOT NULL,
base_generation_digest VARCHAR(71) NOT NULL,
inherited_count BIGINT NOT NULL CHECK(inherited_count>=0),
FOREIGN KEY(job_id) REFERENCES relevance_artifact_generations(job_id),
FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_artifacts (
artifact_digest VARCHAR(71) PRIMARY KEY,
scope_digest VARCHAR(71) NOT NULL,
source_kind VARCHAR(7) NOT NULL CHECK(source_kind IN('message','record')),
source_id VARCHAR(36) NOT NULL,
version_id VARCHAR(36) NOT NULL,
facet_digest VARCHAR(71) NOT NULL,
content_object_id VARCHAR(64) NOT NULL,
space_digest VARCHAR(71) NOT NULL,
UNIQUE(artifact_digest,version_id,content_object_id),
UNIQUE(artifact_digest,source_id,facet_digest),
FOREIGN KEY(scope_digest) REFERENCES relevance_artifact_scopes(scope_digest),
FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest),
FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_artifact_source ON relevance_vector_artifacts(scope_digest,source_id,facet_digest)
/
CREATE TABLE relevance_vector_payloads (
artifact_digest VARCHAR(71) PRIMARY KEY,
version_id VARCHAR(36) NOT NULL,
content_object_id VARCHAR(64) NOT NULL,
vector_data BLOB NOT NULL,
FOREIGN KEY(artifact_digest,version_id,content_object_id)
    REFERENCES relevance_vector_artifacts(artifact_digest,version_id,content_object_id),
FOREIGN KEY(version_id,content_object_id)
    REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_artifact_terms (
artifact_digest VARCHAR(71) NOT NULL,
token VARCHAR(26) NOT NULL,
term_count INTEGER NOT NULL CHECK(term_count BETWEEN 1 AND 32768),
PRIMARY KEY(artifact_digest,token),
FOREIGN KEY(artifact_digest) REFERENCES relevance_vector_payloads(artifact_digest) ON DELETE CASCADE,
CHECK(CHAR_LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_memberships (
lineage_id VARCHAR(36) NOT NULL,
source_id VARCHAR(36) NOT NULL,
facet_digest VARCHAR(71) NOT NULL,
start_epoch BIGINT NOT NULL CHECK(start_epoch>0),
finish_epoch BIGINT,
CHECK(finish_epoch IS NULL OR finish_epoch>start_epoch),
artifact_digest VARCHAR(71) NOT NULL,
open_member INTEGER GENERATED ALWAYS AS (CASE WHEN finish_epoch IS NULL THEN 1 END) STORED,
PRIMARY KEY(lineage_id,source_id,facet_digest,start_epoch),
UNIQUE(lineage_id,source_id,facet_digest,open_member),
FOREIGN KEY(lineage_id) REFERENCES relevance_host_projection_coordination(job_id),
FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest),
FOREIGN KEY(artifact_digest,source_id,facet_digest)
    REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_membership_artifact ON relevance_vector_memberships(artifact_digest)
/
CREATE TABLE relevance_vector_changes (
job_id VARCHAR(36) NOT NULL,
source_id VARCHAR(36) NOT NULL,
facet_digest VARCHAR(71) NOT NULL,
artifact_digest VARCHAR(71),
operation_id VARCHAR(36) NOT NULL,
PRIMARY KEY(job_id,source_id,facet_digest),
FOREIGN KEY(job_id) REFERENCES relevance_artifact_generations(job_id),
FOREIGN KEY(artifact_digest,source_id,facet_digest)
    REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_change_artifact ON relevance_vector_changes(artifact_digest,job_id)
/
CREATE TABLE relevance_vector_batch_completions (
job_id VARCHAR(36) NOT NULL,
operation_id VARCHAR(36) NOT NULL,
input_digest VARCHAR(71) NOT NULL,
PRIMARY KEY(job_id,operation_id),
FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE SQL SECURITY INVOKER VIEW relevance_vector_members AS
SELECT g.job_id,m.source_id,m.facet_digest,m.artifact_digest
FROM relevance_artifact_generations g JOIN relevance_vector_memberships m
    ON m.lineage_id=g.lineage_id AND m.start_epoch<=COALESCE(g.published_epoch,g.base_epoch)
    AND (m.finish_epoch IS NULL OR m.finish_epoch>COALESCE(g.published_epoch,g.base_epoch))
WHERE g.retired=0 AND (g.published_epoch IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM relevance_vector_changes d
    WHERE d.job_id=g.job_id AND d.source_id=m.source_id AND d.facet_digest=m.facet_digest))
UNION ALL
SELECT g.job_id,d.source_id,d.facet_digest,d.artifact_digest
FROM relevance_artifact_generations g JOIN relevance_vector_changes d ON d.job_id=g.job_id
WHERE g.retired=0 AND g.published_epoch IS NULL AND d.artifact_digest IS NOT NULL
/
CREATE SQL SECURITY INVOKER VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
/
CREATE SQL SECURITY INVOKER VIEW relevance_record_vectors AS
SELECT m.job_id,a.version_id,a.facet_digest,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='record'
/
CREATE SQL SECURITY INVOKER VIEW relevance_message_lexical_terms AS
SELECT m.job_id,a.source_id AS message_id,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='message'
/
CREATE SQL SECURITY INVOKER VIEW relevance_record_lexical_terms AS
SELECT m.job_id,a.version_id,a.facet_digest,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='record'
/
CREATE TRIGGER relevance_artifact_immutable BEFORE UPDATE ON relevance_vector_artifacts FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector artifact identity is immutable'; END
/
CREATE TRIGGER relevance_payload_immutable BEFORE UPDATE ON relevance_vector_payloads FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector artifact payload is immutable'; END
/
CREATE TRIGGER relevance_artifact_term_immutable BEFORE UPDATE ON relevance_artifact_terms FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector artifact lexical terms are immutable'; END
/
CREATE TRIGGER relevance_inheritance_immutable BEFORE UPDATE ON relevance_base_inheritances FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector base inheritance is immutable'; END
/
CREATE TRIGGER relevance_inheritance_retained BEFORE DELETE ON relevance_base_inheritances FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector base inheritance is retained'; END
/
CREATE TRIGGER relevance_batch_completion_immutable BEFORE UPDATE ON relevance_vector_batch_completions FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector batch completion is immutable'; END
/
CREATE TRIGGER relevance_batch_completion_retained BEFORE DELETE ON relevance_vector_batch_completions FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector batch completion is retained'; END
/
CREATE TRIGGER relevance_payload_dimensions BEFORE INSERT ON relevance_vector_payloads FOR EACH ROW
BEGIN IF NOT EXISTS (SELECT 1 FROM relevance_vector_artifacts a JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest WHERE a.artifact_digest=NEW.artifact_digest AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector dimensions differ'; END IF; END
/
CREATE TRIGGER relevance_artifact_source_guard BEFORE INSERT ON relevance_vector_artifacts FOR EACH ROW
BEGIN IF NOT ((NEW.source_kind='message' AND NEW.source_id=NEW.version_id AND EXISTS (SELECT 1 FROM relevance_vector_message_versions v WHERE v.message_id=NEW.version_id AND v.content_object_id=NEW.content_object_id)) OR (NEW.source_kind='record' AND EXISTS (SELECT 1 FROM relevance_vector_record_versions v WHERE v.version_id=NEW.version_id AND v.record_id=NEW.source_id AND v.content_object_id=NEW.content_object_id))) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector artifact source binding differs'; END IF; END
/
CREATE TRIGGER relevance_change_scope_insert BEFORE INSERT ON relevance_vector_changes FOR EACH ROW
BEGIN IF NEW.artifact_digest IS NOT NULL AND NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.job_id AND a.artifact_digest=NEW.artifact_digest) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector change scope differs'; END IF; END
/
CREATE TRIGGER relevance_change_scope_update BEFORE UPDATE ON relevance_vector_changes FOR EACH ROW
BEGIN IF NEW.artifact_digest IS NOT NULL AND NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.job_id AND a.artifact_digest=NEW.artifact_digest) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector change scope differs'; END IF; END
/
CREATE TRIGGER relevance_membership_scope BEFORE INSERT ON relevance_vector_memberships FOR EACH ROW
BEGIN IF NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.lineage_id AND a.artifact_digest=NEW.artifact_digest) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector membership scope differs'; END IF; END
/
CREATE TRIGGER mysql_changed_ac181f279edeb59a BEFORE INSERT ON relevance_artifact_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1dc030d0cada5b1b BEFORE UPDATE ON relevance_artifact_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1b94681e8432fe34 BEFORE DELETE ON relevance_artifact_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_81831d1fcdd149b1 BEFORE INSERT ON relevance_artifact_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7b31c53e80f64892 BEFORE UPDATE ON relevance_artifact_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_085c6e62e82ac721 BEFORE DELETE ON relevance_artifact_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_9ef8262c6dada919 BEFORE INSERT ON relevance_base_inheritances FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4b74f1a30c7ea5ce BEFORE UPDATE ON relevance_base_inheritances FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_dc15c8b4efcc8950 BEFORE DELETE ON relevance_base_inheritances FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_3fd06e9ab0a6b1d6 BEFORE INSERT ON relevance_vector_artifacts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5b33d772f28d0af7 BEFORE UPDATE ON relevance_vector_artifacts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_cf8b06a6d1ea7142 BEFORE DELETE ON relevance_vector_artifacts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e0788b3c16199909 BEFORE INSERT ON relevance_vector_payloads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6dcf9766e4200c5e BEFORE UPDATE ON relevance_vector_payloads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_3cd53edd3fdd7aba BEFORE DELETE ON relevance_vector_payloads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7ac2739518b73de7 BEFORE INSERT ON relevance_artifact_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0d3a9449028c21ae BEFORE UPDATE ON relevance_artifact_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_196f8dc3a23b5ffb BEFORE DELETE ON relevance_artifact_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_9a7390ce9a397b53 BEFORE INSERT ON relevance_vector_memberships FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_93d0682371fb605e BEFORE UPDATE ON relevance_vector_memberships FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_d8185b153db04157 BEFORE DELETE ON relevance_vector_memberships FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_85b117c00a72b92d BEFORE INSERT ON relevance_vector_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_9bc282aa67b4de70 BEFORE UPDATE ON relevance_vector_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_105d1b338f1561f9 BEFORE DELETE ON relevance_vector_changes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b3e7d5b7e40c4522 BEFORE INSERT ON relevance_vector_batch_completions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_43171eaa1c03b252 BEFORE UPDATE ON relevance_vector_batch_completions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ce3d92cf5a70cfed BEFORE DELETE ON relevance_vector_batch_completions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
