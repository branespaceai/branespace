ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_text_vector_spaces (
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    provider_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_plugin_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    provider_artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    model_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision_kind NVARCHAR(16) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    dimensions INTEGER NOT NULL,
    query_preprocessing_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    document_preprocessing_id NVARCHAR(510) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    normalization NVARCHAR(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (dimensions BETWEEN 1 AND 8192),
    CHECK (revision_kind IN ('immutable','provider_managed')),
    CHECK (normalization IN ('none','unit_l2'))
)
/
CREATE TABLE relevance_message_vector_generations (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_text_vector_spaces(space_digest)
)
/
CREATE TABLE relevance_vector_message_versions (
    message_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_message_vectors (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    message_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    vector_data VARBINARY(MAX) NOT NULL,
    PRIMARY KEY NONCLUSTERED (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_message_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
)
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 ON relevance_text_vector_spaces AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_1 ON relevance_message_vector_generations AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_2 ON relevance_vector_message_versions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_3 ON relevance_message_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_dimensions ON relevance_message_vectors AFTER INSERT
AS BEGIN SET XACT_ABORT OFF;
    IF EXISTS (SELECT 1 FROM inserted i WHERE NOT EXISTS (SELECT 1 FROM relevance_message_vector_generations g JOIN relevance_text_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=i.job_id AND DATALENGTH(i.vector_data)=s.dimensions*4))
        THROW 50024,'Vector dimensions differ',1;
END
/
