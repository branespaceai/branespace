ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_vector_spaces (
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
CREATE TABLE relevance_vector_generations (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE TABLE relevance_vector_message_versions (
    message_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (DATALENGTH(message_id)<=72),
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (message_id,content_object_id) REFERENCES conversation_relevance_messages(message_id,content_object_id),
    FOREIGN KEY (message_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_message_vectors (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    message_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(message_id)<=72),
    vector_data VARBINARY(MAX) NOT NULL,
    PRIMARY KEY NONCLUSTERED (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
)
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 ON relevance_vector_spaces AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_1 ON relevance_vector_generations AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_2 ON relevance_vector_message_versions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_immutable_3 ON relevance_message_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/
CREATE TRIGGER relevance_vector_dimensions ON relevance_message_vectors AFTER INSERT
AS BEGIN SET XACT_ABORT OFF;
    IF EXISTS (SELECT 1 FROM inserted i WHERE NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=i.job_id AND DATALENGTH(i.vector_data)=s.dimensions*4))
        THROW 50024,'Vector dimensions differ',1;
END
/

CREATE TABLE relevance_message_lexical_terms (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    message_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(message_id)<=72),
    token NVARCHAR(26) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY NONCLUSTERED (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (DATALENGTH(token)=52 AND LEFT(token,2) IN ('u:','b:') AND RIGHT(token,24) NOT LIKE '%[^0-9a-f]%'),
    CHECK (term_count BETWEEN 1 AND 32768)
)
/
CREATE TRIGGER relevance_lexical_immutable ON relevance_message_lexical_terms AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Vector projection facts are immutable',1; END
/

-- Exact owner journal in selected storage; target/base descriptors belong to the parent Job.
CREATE TABLE relevance_projection_operation_journal (
    operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE,
    operation_kind NVARCHAR(12) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    opening_acquisition_generation BIGINT NOT NULL,
    opening_checkpoint_revision BIGINT NOT NULL,
    opening_target_revision BIGINT NOT NULL,
    target_corpus_revision BIGINT NOT NULL,
    from_revision BIGINT NOT NULL,
    through_revision BIGINT NOT NULL,
    batch_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8,
    opened_at NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    execute_request_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8,
    recovery_request_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8,
    state NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    embedding_was_dispatched BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    response_payload NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8,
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
    CHECK (response_payload IS NULL OR (ISJSON(response_payload)=1 AND LEN(response_payload)<=65536))
)
/
CREATE TRIGGER relevance_journal_update_guard ON relevance_projection_operation_journal AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; IF EXISTS (SELECT 1 FROM inserted n FULL JOIN deleted o ON n.operation_id=o.operation_id WHERE n.operation_id IS NULL OR o.operation_id IS NULL OR (o.operation_id<>n.operation_id OR o.job_id<>n.job_id OR o.operation_digest<>n.operation_digest OR o.operation_kind<>n.operation_kind OR o.opening_acquisition_generation<>n.opening_acquisition_generation OR o.opening_checkpoint_revision<>n.opening_checkpoint_revision OR o.opening_target_revision<>n.opening_target_revision OR o.target_corpus_revision<>n.target_corpus_revision OR o.from_revision<>n.from_revision OR o.through_revision<>n.through_revision OR COALESCE(o.batch_digest,'-')<>COALESCE(n.batch_digest,'-') OR o.opened_at<>n.opened_at OR COALESCE(o.execute_request_digest,'-')<>COALESCE(n.execute_request_digest,'-') OR n.revision<>o.revision+1 OR NOT ((o.state='reserved' AND n.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (o.state='embedding_dispatched' AND n.state IN ('completed','effect_unresolved'))) OR (n.state<>'embedding_dispatched' AND n.embedding_was_dispatched<>o.embedding_was_dispatched))) THROW 50025,'Projection journal transition conflicts',1; END
/
CREATE TRIGGER relevance_journal_delete_guard ON relevance_projection_operation_journal AFTER DELETE AS BEGIN SET XACT_ABORT OFF; THROW 50025,'Projection journal history is retained',1; END
/

-- Explicit retirement is distinct from the retained uncertain operation.
CREATE TABLE relevance_projection_retirements (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    request_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(DATALENGTH(request_digest)=142 AND LEFT(request_digest,7)='sha256:' AND SUBSTRING(request_digest,8,64) NOT LIKE '%[^0-9a-f]%' COLLATE Latin1_General_100_BIN2_UTF8)
)
/

CREATE TRIGGER relevance_retirement_guard ON relevance_projection_retirements AFTER UPDATE, DELETE AS
BEGIN SET XACT_ABORT OFF; THROW 50026,'Projection retirement history is immutable',1; END
/

-- Publication progress is separate from Core checkpoint settlement and query promotion.
CREATE TABLE relevance_projection_generations (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    base_job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8,
    created_operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    last_operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state NVARCHAR(12) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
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
)
/

CREATE TRIGGER relevance_generation_update_guard ON relevance_projection_generations AFTER UPDATE AS
BEGIN
    SET XACT_ABORT OFF;
    IF EXISTS (SELECT 1 FROM inserted n FULL JOIN deleted o ON n.job_id=o.job_id
        WHERE n.job_id IS NULL OR o.job_id IS NULL OR (o.job_id<>n.job_id
    OR COALESCE(o.base_job_id,'-')<>COALESCE(n.base_job_id,'-')
    OR o.created_operation_id<>n.created_operation_id
    OR (o.state<>'building' AND NOT (o.state='ready' AND n.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=o.job_id)))
    OR n.revision<>o.revision+1
    OR n.indexed_through_revision<o.indexed_through_revision
    OR n.inherited_state_materialized<o.inherited_state_materialized))
        THROW 50026,'Projection generation transition conflicts',1;
END
/
CREATE TRIGGER relevance_generation_delete_guard ON relevance_projection_generations AFTER DELETE AS
BEGIN SET XACT_ABORT OFF; THROW 50026,'Projection generation history is retained',1; END
/

-- Rebuildable record/facet vectors; original source graphs remain canonical.
CREATE TABLE relevance_vector_facets (
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    source_plugin_id NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    facet_id NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK(DATALENGTH(facet_digest)=142 AND LEFT(facet_digest,7)='sha256:' AND SUBSTRING(facet_digest,8,64) NOT LIKE '%[^0-9a-f]%' COLLATE Latin1_General_100_BIN2_UTF8)
)
/
CREATE TABLE relevance_vector_generation_facets (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
)
/
CREATE TABLE relevance_vector_record_versions (
    version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL CHECK (DATALENGTH(version_id)<=72),
    record_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(record_id)<=72),
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
)
/
CREATE TABLE relevance_record_vectors (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(version_id)<=72),
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    vector_data VARBINARY(MAX) NOT NULL,
    PRIMARY KEY NONCLUSTERED(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_record_lexical_terms (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(version_id)<=72),
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    token NVARCHAR(26) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    term_count BIGINT NOT NULL,
    PRIMARY KEY NONCLUSTERED(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(LEN(token)=26 AND LEFT(token,2) IN ('u:','b:') AND SUBSTRING(token,3,24) NOT LIKE '%[^0-9a-f]%' COLLATE Latin1_General_100_BIN2_UTF8),
    CHECK(term_count BETWEEN 1 AND 32768)
)
/
CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id)
/
CREATE TRIGGER relevance_record_immutable_0 ON relevance_vector_facets AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE TRIGGER relevance_record_immutable_1 ON relevance_vector_generation_facets AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE TRIGGER relevance_record_immutable_2 ON relevance_vector_record_versions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE TRIGGER relevance_record_immutable_3 ON relevance_record_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE TRIGGER relevance_record_immutable_4 ON relevance_record_lexical_terms AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Record vector facts are immutable',1; END
/
CREATE TRIGGER relevance_record_dimensions ON relevance_record_vectors AFTER INSERT AS BEGIN SET XACT_ABORT OFF; IF EXISTS (SELECT 1 FROM inserted i LEFT JOIN relevance_vector_generations g ON g.job_id=i.job_id LEFT JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE s.space_digest IS NULL OR DATALENGTH(i.vector_data)<>s.dimensions*4) THROW 50024,'Vector dimensions differ',1; END
/
