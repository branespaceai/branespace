ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_text_vector_spaces (
    space_digest VARCHAR2(71 CHAR) PRIMARY KEY NOT NULL,
    provider_id VARCHAR2(255 CHAR) NOT NULL,
    provider_plugin_id VARCHAR2(255 CHAR) NOT NULL,
    provider_artifact_digest VARCHAR2(71 CHAR) NOT NULL,
    model_id VARCHAR2(255 CHAR) NOT NULL,
    revision_kind VARCHAR2(16 CHAR) NOT NULL,
    revision_id VARCHAR2(255 CHAR) NOT NULL,
    dimensions NUMBER(10) NOT NULL,
    query_preprocessing_id VARCHAR2(255 CHAR) NOT NULL,
    document_preprocessing_id VARCHAR2(255 CHAR) NOT NULL,
    normalization VARCHAR2(7 CHAR) NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
)
/
CREATE TABLE relevance_message_vector_generations (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY NOT NULL,
    space_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_text_vector_spaces(space_digest)
)
/
CREATE TABLE relevance_vector_message_versions (
    message_id VARCHAR2(36 CHAR) PRIMARY KEY NOT NULL,
    content_object_id VARCHAR2(64 CHAR) NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_message_vectors (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    message_id VARCHAR2(36 CHAR) NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_message_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
)
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_text_vector_spaces BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_message_vector_generations BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors FOR EACH ROW
DECLARE matches NUMBER; BEGIN
    SELECT COUNT(*) INTO matches FROM relevance_message_vector_generations g JOIN relevance_text_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=:NEW.job_id AND DBMS_LOB.GETLENGTH(:NEW.vector_data)=s.dimensions*4;
    IF matches<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector dimensions differ'); END IF;
END;
/
