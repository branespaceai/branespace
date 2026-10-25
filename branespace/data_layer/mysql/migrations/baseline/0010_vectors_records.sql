ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_vector_spaces (
    space_digest VARCHAR(71) PRIMARY KEY NOT NULL,
    provider_id VARCHAR(255) NOT NULL,
    provider_plugin_id VARCHAR(255) NOT NULL,
    provider_artifact_digest VARCHAR(71) NOT NULL,
    model_id VARCHAR(255) NOT NULL,
    revision_kind VARCHAR(16) NOT NULL,
    revision_id VARCHAR(255) NOT NULL,
    dimensions INTEGER NOT NULL,
    query_preprocessing_id VARCHAR(255) NOT NULL,
    document_preprocessing_id VARCHAR(255) NOT NULL,
    normalization VARCHAR(7) NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_generations (
    job_id VARCHAR(36) PRIMARY KEY NOT NULL,
    space_digest VARCHAR(71) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_message_versions (
    message_id VARCHAR(36) PRIMARY KEY NOT NULL,
    content_object_id VARCHAR(64) NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_message_vectors (
    job_id VARCHAR(36) NOT NULL,
    message_id VARCHAR(36) NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_vector_spaces FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_vector_generations FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors FOR EACH ROW
BEGIN
    IF NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector dimensions differ';
    END IF;
END
/
CREATE TABLE relevance_message_lexical_terms (
    job_id VARCHAR(36) NOT NULL,
    message_id VARCHAR(36) NOT NULL,
    token VARCHAR(26) NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (CHAR_LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c')),
    CHECK (term_count BETWEEN 1 AND 32768)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER relevance_lexical_immutable BEFORE UPDATE ON relevance_message_lexical_terms FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
-- Exact owner journal in selected storage; target/base descriptors belong to the parent Job.
CREATE TABLE relevance_projection_operation_journal (
    operation_id VARCHAR(36) NOT NULL PRIMARY KEY,
    job_id VARCHAR(36) NOT NULL,
    operation_digest VARCHAR(71) NOT NULL UNIQUE,
    operation_kind VARCHAR(12) NOT NULL,
    opening_acquisition_generation BIGINT NOT NULL,
    opening_checkpoint_revision BIGINT NOT NULL,
    opening_target_revision BIGINT NOT NULL,
    target_corpus_revision BIGINT NOT NULL,
    from_revision BIGINT NOT NULL,
    through_revision BIGINT NOT NULL,
    batch_digest VARCHAR(71),
    opened_at VARCHAR(64) NOT NULL,
    execute_request_digest VARCHAR(71),
    recovery_request_digest VARCHAR(71),
    state VARCHAR(24) NOT NULL,
    embedding_was_dispatched BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    response_payload LONGTEXT,
    UNIQUE (job_id,operation_id),
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK (operation_kind IN ('seed','apply','finalize')),
    CHECK (opening_acquisition_generation BETWEEN 1 AND 9007199254740991),
    CHECK (opening_checkpoint_revision BETWEEN 0 AND 9007199254740991),
    CHECK (opening_target_revision BETWEEN 0 AND 9007199254740991),
    CHECK (target_corpus_revision BETWEEN 0 AND 9007199254740991),
    CHECK (from_revision BETWEEN 0 AND 9007199254740991),
    CHECK (through_revision BETWEEN 0 AND 9007199254740991),
    CHECK (revision BETWEEN 0 AND 9007199254740991),
    CHECK ((operation_kind='apply' AND batch_digest IS NOT NULL AND from_revision>=1 AND through_revision>=from_revision AND through_revision<=target_corpus_revision) OR (operation_kind='seed' AND batch_digest IS NULL AND from_revision=0) OR (operation_kind='finalize' AND batch_digest IS NULL AND from_revision=target_corpus_revision AND through_revision=target_corpus_revision)),
    CHECK (state IN ('reserved','embedding_dispatched','completed','aborted','effect_unresolved')),
    CHECK (embedding_was_dispatched IN (0,1)),
    CHECK (operation_kind='apply' OR embedding_was_dispatched=0),
    CHECK (state NOT IN ('reserved','aborted') OR embedding_was_dispatched=0),
    CHECK (state<>'embedding_dispatched' OR embedding_was_dispatched=1),
    CHECK (state IN ('aborted','effect_unresolved') OR execute_request_digest IS NOT NULL),
    CHECK ((state IN ('aborted','effect_unresolved') AND recovery_request_digest IS NOT NULL) OR (state NOT IN ('aborted','effect_unresolved') AND recovery_request_digest IS NULL)),
    CHECK ((state IN ('reserved','embedding_dispatched') AND response_payload IS NULL) OR (state IN ('completed','aborted','effect_unresolved') AND response_payload IS NOT NULL)),
    CHECK (response_payload IS NULL OR (JSON_VALID(response_payload) AND JSON_TYPE(CAST(response_payload AS JSON))='OBJECT' AND CHAR_LENGTH(response_payload)<=65536))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER relevance_journal_update_guard BEFORE UPDATE ON relevance_projection_operation_journal FOR EACH ROW BEGIN IF (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Projection journal transition conflicts'; END IF; END
/
CREATE TRIGGER relevance_journal_delete_guard BEFORE DELETE ON relevance_projection_operation_journal FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Projection journal history is retained'; END
/
-- Explicit retirement is distinct from the retained uncertain operation.
CREATE TABLE relevance_projection_retirements (
    job_id VARCHAR(36) NOT NULL PRIMARY KEY,
    request_digest VARCHAR(71) NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(CHAR_LENGTH(request_digest)=71 AND REGEXP_LIKE(request_digest,'^sha256:[0-9a-f]{64}$','c'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER relevance_retirement_update_guard BEFORE UPDATE ON relevance_projection_retirements
FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Projection retirement history is immutable'; END
/
CREATE TRIGGER relevance_retirement_delete_guard BEFORE DELETE ON relevance_projection_retirements
FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Projection retirement history is immutable'; END
/
-- Publication progress is separate from Core checkpoint settlement and query promotion.
CREATE TABLE relevance_projection_generations (
    job_id VARCHAR(36) NOT NULL PRIMARY KEY,
    base_job_id VARCHAR(36),
    created_operation_id VARCHAR(36) NOT NULL,
    last_operation_id VARCHAR(36) NOT NULL,
    state VARCHAR(12) NOT NULL,
    indexed_through_revision BIGINT NOT NULL,
    inherited_state_materialized BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (base_job_id) REFERENCES relevance_projection_generations(job_id),
    FOREIGN KEY (job_id,created_operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id),
    FOREIGN KEY (job_id,last_operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id),
    CHECK (base_job_id IS NULL OR base_job_id<>job_id),
    CHECK (state IN ('building','ready','abandoned')),
    CHECK (indexed_through_revision BETWEEN 0 AND 9007199254740991),
    CHECK (revision BETWEEN 0 AND 9007199254740991),
    CHECK (inherited_state_materialized IN (0,1)),
    CHECK (base_job_id IS NOT NULL OR inherited_state_materialized=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER relevance_generation_update_guard BEFORE UPDATE ON relevance_projection_generations
FOR EACH ROW BEGIN
    IF (OLD.job_id<>NEW.job_id
    OR COALESCE(OLD.base_job_id,'-')<>COALESCE(NEW.base_job_id,'-')
    OR OLD.created_operation_id<>NEW.created_operation_id
    OR (OLD.state<>'building' AND NOT (OLD.state='ready' AND NEW.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=OLD.job_id)))
    OR NEW.revision<>OLD.revision+1
    OR NEW.indexed_through_revision<OLD.indexed_through_revision
    OR NEW.inherited_state_materialized<OLD.inherited_state_materialized) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Projection generation transition conflicts'; END IF;
END
/
CREATE TRIGGER relevance_generation_delete_guard BEFORE DELETE ON relevance_projection_generations
FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Projection generation history is retained'; END
/
-- Rebuildable record/facet vectors; original source graphs remain canonical.
CREATE TABLE relevance_vector_facets (
    facet_digest VARCHAR(71) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin PRIMARY KEY NOT NULL,
    source_plugin_id LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    facet_id LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    CHECK(CHAR_LENGTH(facet_digest)=71 AND REGEXP_LIKE(facet_digest,'^sha256:[0-9a-f]{64}$','c'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_generation_facets (
    job_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    facet_digest VARCHAR(71) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    PRIMARY KEY(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_vector_record_versions (
    version_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin PRIMARY KEY NOT NULL,
    record_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    content_object_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_record_vectors (
    job_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    version_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    facet_digest VARCHAR(71) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    vector_data LONGBLOB NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relevance_record_lexical_terms (
    job_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    version_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    facet_digest VARCHAR(71) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    token VARCHAR(26) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin NOT NULL,
    term_count BIGINT NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(CHAR_LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c')),
    CHECK(term_count BETWEEN 1 AND 32768)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id)
/
CREATE TRIGGER relevance_record_immutable_0 BEFORE UPDATE ON relevance_vector_facets FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Record vector facts are immutable'; END
/
CREATE TRIGGER relevance_record_immutable_1 BEFORE UPDATE ON relevance_vector_generation_facets FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Record vector facts are immutable'; END
/
CREATE TRIGGER relevance_record_immutable_2 BEFORE UPDATE ON relevance_vector_record_versions FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Record vector facts are immutable'; END
/
CREATE TRIGGER relevance_record_immutable_3 BEFORE UPDATE ON relevance_record_vectors FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Record vector facts are immutable'; END
/
CREATE TRIGGER relevance_record_immutable_4 BEFORE UPDATE ON relevance_record_lexical_terms FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Record vector facts are immutable'; END
/
CREATE TRIGGER relevance_record_dimensions BEFORE INSERT ON relevance_record_vectors FOR EACH ROW BEGIN IF NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector dimensions differ'; END IF; END
/
CREATE TRIGGER mysql_changed_df89a9787f7f1559 BEFORE INSERT ON relevance_message_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5ad4f2ebaf76d988 BEFORE UPDATE ON relevance_message_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1ad536b404d29f5e BEFORE DELETE ON relevance_message_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_dc6594d974eae65d BEFORE INSERT ON relevance_message_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f01765df2ff830b3 BEFORE UPDATE ON relevance_message_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_8272131719661eae BEFORE DELETE ON relevance_message_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_3d34a4170e3c6a81 BEFORE INSERT ON relevance_projection_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0ea1ccfcb0c3c6fa BEFORE UPDATE ON relevance_projection_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f19de4e47d30c314 BEFORE DELETE ON relevance_projection_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_33289365eec610e2 BEFORE INSERT ON relevance_projection_operation_journal FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_70e675a0a2e04b97 BEFORE UPDATE ON relevance_projection_operation_journal FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_8bb78333d23b14a2 BEFORE DELETE ON relevance_projection_operation_journal FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_175a03c96c89053c BEFORE INSERT ON relevance_projection_retirements FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_34a0dcc06b8e8165 BEFORE UPDATE ON relevance_projection_retirements FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5ba4eff2a809e3ec BEFORE DELETE ON relevance_projection_retirements FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5ee6653111e67e7d BEFORE INSERT ON relevance_record_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4c19cbe20a0fbdb3 BEFORE UPDATE ON relevance_record_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7a17476c8de8377f BEFORE DELETE ON relevance_record_lexical_terms FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_bd4cd39eb5d98ed7 BEFORE INSERT ON relevance_record_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_00723598c49bb698 BEFORE UPDATE ON relevance_record_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b969a59f749459ba BEFORE DELETE ON relevance_record_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_9bce3849712483e9 BEFORE INSERT ON relevance_vector_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1ab3a6c2dd071ead BEFORE UPDATE ON relevance_vector_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_2a40655de89d3061 BEFORE DELETE ON relevance_vector_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_aa4027bd713b0005 BEFORE INSERT ON relevance_vector_generation_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_08f19440a460ed3c BEFORE UPDATE ON relevance_vector_generation_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_246160c4e81ae817 BEFORE DELETE ON relevance_vector_generation_facets FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a29aabb4e9434d9b BEFORE INSERT ON relevance_vector_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5d784a2cd6fe0143 BEFORE UPDATE ON relevance_vector_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_36c617f2bc575d84 BEFORE DELETE ON relevance_vector_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_cbf161b9a884bb55 BEFORE INSERT ON relevance_vector_message_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1d6935dded12b0e3 BEFORE UPDATE ON relevance_vector_message_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_7e69714707306e2a BEFORE DELETE ON relevance_vector_message_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_3880db0ba8055485 BEFORE INSERT ON relevance_vector_record_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e361c55d4ccf5f7a BEFORE UPDATE ON relevance_vector_record_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1c76ec14f4f2d4a9 BEFORE DELETE ON relevance_vector_record_versions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ce6cb226979c072d BEFORE INSERT ON relevance_vector_spaces FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_925c092c15279bdc BEFORE UPDATE ON relevance_vector_spaces FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_032024eb832eecbb BEFORE DELETE ON relevance_vector_spaces FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    plugin_id VARCHAR(512) NOT NULL,
    memory_scope_id VARCHAR(255) NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_observations (
    scope_key VARCHAR(64) NOT NULL,
    observation_id VARCHAR(255) NOT NULL,
    operation_binding_digest VARCHAR(71) NOT NULL,
    causal_exclusion_id VARCHAR(255) NOT NULL,
    disposition VARCHAR(8) NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_generations (
    scope_key VARCHAR(64) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    space_digest VARCHAR(71) NOT NULL,
    desired_settings_revision VARCHAR(255) NOT NULL,
    origin_observation_id VARCHAR(255),
    origin_job_id VARCHAR(36),
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_active (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    generation_pin VARCHAR(255) NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_retentions (
    mutation_sequence BIGINT AUTO_INCREMENT PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    observation_id VARCHAR(255) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_revisions (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id VARCHAR(255) NOT NULL,
    proposition_ordinal BIGINT NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text LONGTEXT NOT NULL,
    PRIMARY KEY(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_items (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    current_revision BIGINT NOT NULL,
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_vectors (
    scope_key VARCHAR(64) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    revision BIGINT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence)
/
CREATE TRIGGER memory_corpus_dimensions BEFORE INSERT ON memory_corpus_vectors FOR EACH ROW BEGIN IF NOT EXISTS(SELECT 1 FROM memory_corpus_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.scope_key=NEW.scope_key AND g.generation_pin=NEW.generation_pin AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory vector dimensions differ'; END IF; END
/
CREATE TRIGGER memory_corpus_immutable_0 BEFORE UPDATE ON memory_corpus_generations FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_1 BEFORE UPDATE ON memory_corpus_retentions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_2 BEFORE UPDATE ON memory_corpus_revisions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_3 BEFORE UPDATE ON memory_corpus_vectors FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TABLE memory_corpus_forget_actions (
    action_key VARCHAR(64) NOT NULL PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    action_id VARCHAR(36) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    expected_revision BIGINT NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome VARCHAR(24) NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_tombstones (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key VARCHAR(64) NOT NULL UNIQUE,
    outcome VARCHAR(24) NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_write_fences (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    job_id VARCHAR(36) NOT NULL UNIQUE,
    phase VARCHAR(8) NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER memory_corpus_immutable_4_update BEFORE UPDATE ON memory_corpus_forget_actions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_4_delete BEFORE DELETE ON memory_corpus_forget_actions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_5_update BEFORE UPDATE ON memory_corpus_tombstones FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_5_delete BEFORE DELETE ON memory_corpus_tombstones FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id)
/
CREATE TABLE memory_corpus_rebuilds (
    job_id VARCHAR(36) NOT NULL PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    source_generation_pin VARCHAR(255) NOT NULL,
    target_generation_pin VARCHAR(255) NOT NULL,
    state VARCHAR(255) NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water BIGINT NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence BIGINT NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id VARCHAR(255),
    promotion_high_water BIGINT,
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER memory_corpus_rebuild_guard BEFORE UPDATE ON memory_corpus_rebuilds FOR EACH ROW
BEGIN
    IF NEW.job_id<>OLD.job_id OR NEW.scope_key<>OLD.scope_key OR NEW.source_generation_pin<>OLD.source_generation_pin OR NEW.target_generation_pin<>OLD.target_generation_pin OR NEW.source_high_water<>OLD.source_high_water OR OLD.state IN ('promoted','abandoned') OR NOT ((OLD.state='building' AND NEW.state IN ('building','ready','abandoned')) OR (OLD.state='ready' AND NEW.state IN ('promoted','abandoned'))) OR NEW.checkpoint_sequence<OLD.checkpoint_sequence OR (OLD.state='ready' AND (NEW.checkpoint_sequence<>OLD.checkpoint_sequence OR COALESCE(NEW.last_memory_id,'-')<>COALESCE(OLD.last_memory_id,'-'))) OR (NEW.checkpoint_sequence=OLD.checkpoint_sequence AND OLD.last_memory_id IS NOT NULL AND (NEW.last_memory_id IS NULL OR NEW.last_memory_id<OLD.last_memory_id)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Memory rebuild transition conflicts'; END IF;
END
/
CREATE TRIGGER memory_corpus_rebuild_no_delete BEFORE DELETE ON memory_corpus_rebuilds FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Memory rebuild receipt is retained'
/
CREATE TRIGGER mysql_changed_98afda6618208c07 BEFORE INSERT ON memory_corpus_active FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ba7c4fea2434e7bc BEFORE UPDATE ON memory_corpus_active FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_986db925bb9ae253 BEFORE DELETE ON memory_corpus_active FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a8e9bf8bccfcff5e BEFORE INSERT ON memory_corpus_forget_actions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_02af8a870ccbfaf0 BEFORE UPDATE ON memory_corpus_forget_actions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e1e3e14e17159d12 BEFORE DELETE ON memory_corpus_forget_actions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_d1545bf8f07f5e7f BEFORE INSERT ON memory_corpus_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_747257285d9a9a93 BEFORE UPDATE ON memory_corpus_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_33c5d710e129651f BEFORE DELETE ON memory_corpus_generations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ba310eb6246c26bb BEFORE INSERT ON memory_corpus_items FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_994330e868713503 BEFORE UPDATE ON memory_corpus_items FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_acb7d63cee92e5ec BEFORE DELETE ON memory_corpus_items FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_2a326a9c065a9a88 BEFORE INSERT ON memory_corpus_observations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ce976d41e3e55627 BEFORE UPDATE ON memory_corpus_observations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ae3489a5c988ae9a BEFORE DELETE ON memory_corpus_observations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f069de49bcab01be BEFORE INSERT ON memory_corpus_rebuilds FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_9b1d175097fdf573 BEFORE UPDATE ON memory_corpus_rebuilds FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_cc68e03dfee2af7d BEFORE DELETE ON memory_corpus_rebuilds FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_bffe5ad7c874118e BEFORE INSERT ON memory_corpus_retentions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_aebda4a1530167bb BEFORE UPDATE ON memory_corpus_retentions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1b762525470b9ce3 BEFORE DELETE ON memory_corpus_retentions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_19da2f9e73d8c3b1 BEFORE INSERT ON memory_corpus_revisions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6cdcb876af7f877c BEFORE UPDATE ON memory_corpus_revisions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_634c6ee16c19c6dc BEFORE DELETE ON memory_corpus_revisions FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_8e044e1b110a17be BEFORE INSERT ON memory_corpus_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_68f294daeee1ad0e BEFORE UPDATE ON memory_corpus_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_46cd91f014ef9ce1 BEFORE DELETE ON memory_corpus_scopes FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b10a444246be1ff9 BEFORE INSERT ON memory_corpus_tombstones FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_65b06cc28752e3d9 BEFORE UPDATE ON memory_corpus_tombstones FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_cf713ceb5d1fc547 BEFORE DELETE ON memory_corpus_tombstones FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_1c57b40f56cf5fe2 BEFORE INSERT ON memory_corpus_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_352f43f4b714c6aa BEFORE UPDATE ON memory_corpus_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_80945148b7e8b51c BEFORE DELETE ON memory_corpus_vectors FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0f4b3f40f6c8b696 BEFORE INSERT ON memory_corpus_write_fences FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_10adad1da3daa556 BEFORE UPDATE ON memory_corpus_write_fences FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e15bf7506c69811e BEFORE DELETE ON memory_corpus_write_fences FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
-- Operator-owned preparation journals; events retain canonical facts.
CREATE TABLE plugin_record_field_layouts (
    layout_digest VARCHAR(71) PRIMARY KEY,
    type_key BINARY(32) NOT NULL UNIQUE,
    declaring_plugin_id LONGTEXT NOT NULL,
    record_type_id LONGTEXT NOT NULL,
    declaration_digest VARCHAR(71) NOT NULL,
    compiler_id VARCHAR(128) NOT NULL,
    root_table VARCHAR(64) NOT NULL UNIQUE,
    runtime_account VARCHAR(288) NOT NULL,
    layout_brane_id VARCHAR(512) NOT NULL UNIQUE,
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    FOREIGN KEY(layout_brane_id) REFERENCES branes(id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_field_objects (
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    object_name VARCHAR(64) NOT NULL UNIQUE,
    object_kind VARCHAR(7) NOT NULL CHECK(object_kind IN ('table','trigger')),
    definition_digest VARCHAR(71) NOT NULL,
    PRIMARY KEY(layout_digest,ordinal),
    FOREIGN KEY(layout_digest) REFERENCES plugin_record_field_layouts(layout_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_field_steps (
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL,
    step VARCHAR(6) NOT NULL CHECK(step IN ('object','grant')),
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    PRIMARY KEY(layout_digest,ordinal,step),
    FOREIGN KEY(layout_digest,ordinal) REFERENCES plugin_record_field_objects(layout_digest,ordinal),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest VARCHAR(71) PRIMARY KEY,
    declaring_plugin_id LONGTEXT NOT NULL,
    plugin_version LONGTEXT NOT NULL,
    manifest_digest VARCHAR(71) NOT NULL,
    runtime_artifact_revision VARCHAR(71),
    runtime_account VARCHAR(288) NOT NULL,
    preparation_brane_id VARCHAR(512) NOT NULL UNIQUE,
    intent_event_id VARCHAR(512) NOT NULL UNIQUE,
    completion_event_id VARCHAR(512) UNIQUE,
    FOREIGN KEY(preparation_brane_id) REFERENCES branes(id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest VARCHAR(71) NOT NULL,
    layout_digest VARCHAR(71) NOT NULL,
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    PRIMARY KEY(request_digest,layout_digest),
    UNIQUE(request_digest,ordinal),
    FOREIGN KEY(request_digest) REFERENCES plugin_record_schema_preparations(request_digest),
    FOREIGN KEY(layout_digest) REFERENCES plugin_record_field_layouts(layout_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER mysql_changed_bdc75c61715da7ec BEFORE INSERT ON plugin_record_field_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_30f94252fc643767 BEFORE UPDATE ON plugin_record_field_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6b8efb1e10b913b3 BEFORE DELETE ON plugin_record_field_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a305c61ee8feb210 BEFORE INSERT ON plugin_record_field_objects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5825db22efe4148e BEFORE UPDATE ON plugin_record_field_objects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_070f9e5d04eb2cb4 BEFORE DELETE ON plugin_record_field_objects FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_2e8a4a74d60bb01f BEFORE INSERT ON plugin_record_field_steps FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4695767efb3ac019 BEFORE UPDATE ON plugin_record_field_steps FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_14234ff669318ff5 BEFORE DELETE ON plugin_record_field_steps FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_cf932057dbd213c5 BEFORE INSERT ON plugin_record_preparation_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_76498ad2a8095b35 BEFORE UPDATE ON plugin_record_preparation_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e34c94052f218258 BEFORE DELETE ON plugin_record_preparation_layouts FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_e192d92ff0a721d8 BEFORE INSERT ON plugin_record_schema_preparations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_41c298e59a3ae94b BEFORE UPDATE ON plugin_record_schema_preparations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_47307d0a7dc6d848 BEFORE DELETE ON plugin_record_schema_preparations FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
