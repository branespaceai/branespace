CREATE UNIQUE INDEX relevance_message_content_key ON conversation_relevance_messages(message_id,content_object_id);

-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_text_vector_spaces (
    space_digest TEXT PRIMARY KEY NOT NULL,
    provider_id TEXT NOT NULL,
    provider_plugin_id TEXT NOT NULL,
    provider_artifact_digest TEXT NOT NULL,
    model_id TEXT NOT NULL,
    revision_kind TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    query_preprocessing_id TEXT NOT NULL,
    document_preprocessing_id TEXT NOT NULL,
    normalization TEXT NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
);

CREATE TABLE relevance_message_vector_generations (
    job_id TEXT PRIMARY KEY NOT NULL,
    space_digest TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_text_vector_spaces(space_digest)
);

CREATE TABLE relevance_vector_message_versions (
    message_id TEXT PRIMARY KEY NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
);

CREATE TABLE relevance_message_vectors (
    job_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_message_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
);

CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id);

CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_text_vector_spaces BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_message_vector_generations BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors
WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (SELECT 1 FROM relevance_message_vector_generations g JOIN relevance_text_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND length(NEW.vector_data)=s.dimensions*4)
BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;
