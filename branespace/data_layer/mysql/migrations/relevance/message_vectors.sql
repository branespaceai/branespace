ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_text_vector_spaces (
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
CREATE TABLE relevance_message_vector_generations (
    job_id VARCHAR(36) PRIMARY KEY NOT NULL,
    space_digest VARCHAR(71) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_text_vector_spaces(space_digest)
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
    FOREIGN KEY (job_id) REFERENCES relevance_message_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_text_vector_spaces FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_message_vector_generations FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector projection facts are immutable'; END
/
CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors FOR EACH ROW
BEGIN
    IF NOT EXISTS (SELECT 1 FROM relevance_message_vector_generations g JOIN relevance_text_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Vector dimensions differ';
    END IF;
END
/
