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
    operation_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT relevance_projection_operation_journal_uq_1 UNIQUE,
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
    CONSTRAINT relevance_projection_operation_journal_uq_2 UNIQUE (job_id,operation_id),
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
-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    plugin_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_scope_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    CONSTRAINT memory_corpus_scopes_uq_1 UNIQUE(plugin_id,memory_scope_id)
)
/
CREATE TABLE memory_corpus_observations (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_binding_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    causal_exclusion_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    disposition NVARCHAR(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY NONCLUSTERED(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_generations (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    desired_settings_revision NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    origin_observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8,
    origin_job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    CONSTRAINT memory_corpus_generations_uq_1 UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY NONCLUSTERED(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE TABLE memory_corpus_active (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_retentions (
    mutation_sequence BIGINT IDENTITY(1,1) PRIMARY KEY NONCLUSTERED,
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    CONSTRAINT memory_corpus_retentions_uq_1 UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_revisions (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    proposition_ordinal BIGINT NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text NVARCHAR(MAX) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id,revision),
    CONSTRAINT memory_corpus_revisions_uq_1 UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
)
/
CREATE TABLE memory_corpus_items (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    current_revision BIGINT NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
)
/
CREATE TABLE memory_corpus_vectors (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL,
    vector_data VARBINARY(MAX) NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
)
/
CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence)
/
CREATE TRIGGER memory_corpus_dimensions ON memory_corpus_vectors AFTER INSERT AS BEGIN SET XACT_ABORT OFF; IF EXISTS(SELECT 1 FROM inserted i LEFT JOIN memory_corpus_generations g ON g.scope_key=i.scope_key AND g.generation_pin=i.generation_pin LEFT JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE s.space_digest IS NULL OR DATALENGTH(i.vector_data)<>s.dimensions*4) THROW 50024,'Memory vector dimensions differ',1; END
/
CREATE TRIGGER memory_corpus_immutable_0 ON memory_corpus_generations AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_1 ON memory_corpus_retentions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_2 ON memory_corpus_revisions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_3 ON memory_corpus_vectors AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TABLE memory_corpus_forget_actions (
    action_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    action_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expected_revision BIGINT NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    CONSTRAINT memory_corpus_forget_actions_uq_1 UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_tombstones (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT memory_corpus_tombstones_uq_1 UNIQUE,
    outcome NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
)
/
CREATE TABLE memory_corpus_write_fences (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT memory_corpus_write_fences_uq_1 UNIQUE,
    phase NVARCHAR(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
)
/
CREATE TRIGGER memory_corpus_immutable_4_update ON memory_corpus_forget_actions AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_4_delete ON memory_corpus_forget_actions AFTER DELETE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_5_update ON memory_corpus_tombstones AFTER UPDATE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE TRIGGER memory_corpus_immutable_5_delete ON memory_corpus_tombstones AFTER DELETE AS BEGIN SET XACT_ABORT OFF; THROW 50024,'Memory facts are immutable',1; END
/
CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id) WHERE origin_job_id IS NOT NULL
/
CREATE TABLE memory_corpus_rebuilds (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water BIGINT NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence BIGINT NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8,
    promotion_high_water BIGINT,
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
)
/
CREATE TRIGGER memory_corpus_rebuild_guard ON memory_corpus_rebuilds AFTER UPDATE, DELETE AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS(SELECT 1 FROM deleted d LEFT JOIN inserted i ON i.job_id=d.job_id WHERE i.job_id IS NULL)
       OR EXISTS(SELECT 1 FROM inserted i JOIN deleted d ON d.job_id=i.job_id WHERE i.job_id<>d.job_id OR i.scope_key<>d.scope_key OR i.source_generation_pin<>d.source_generation_pin OR i.target_generation_pin<>d.target_generation_pin OR i.source_high_water<>d.source_high_water OR d.state IN ('promoted','abandoned') OR NOT ((d.state='building' AND i.state IN ('building','ready','abandoned')) OR (d.state='ready' AND i.state IN ('promoted','abandoned'))) OR i.checkpoint_sequence<d.checkpoint_sequence OR (d.state='ready' AND (i.checkpoint_sequence<>d.checkpoint_sequence OR COALESCE(i.last_memory_id,'-')<>COALESCE(d.last_memory_id,'-'))) OR (i.checkpoint_sequence=d.checkpoint_sequence AND d.last_memory_id IS NOT NULL AND (i.last_memory_id IS NULL OR i.last_memory_id<d.last_memory_id)))
        THROW 51000, 'Memory rebuild transition conflicts', 1;
END
/
-- Operator-owned preparation projections; canonical facts remain branes/events.
CREATE TABLE plugin_record_field_layouts (
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    type_key BINARY(32) NOT NULL CONSTRAINT plugin_record_field_layouts_uq_1 UNIQUE NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaration_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    compiler_id nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    root_table nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_field_layouts_uq_2 UNIQUE NONCLUSTERED,
    runtime_user nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    catalog_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    layout_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_field_layouts_uq_3 UNIQUE NONCLUSTERED REFERENCES branes(id),
    intent_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_field_layouts_uq_4 UNIQUE NONCLUSTERED REFERENCES events(id),
    completion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 REFERENCES events(id),
    CHECK ((catalog_digest IS NULL AND completion_event_id IS NULL) OR
           (catalog_digest IS NOT NULL AND completion_event_id IS NOT NULL))
)
/
CREATE UNIQUE INDEX plugin_record_field_layouts_settled ON plugin_record_field_layouts(completion_event_id) WHERE completion_event_id IS NOT NULL
/
CREATE TABLE plugin_record_field_objects (
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    object_name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_field_objects_uq_1 UNIQUE NONCLUSTERED,
    object_kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(object_kind IN ('table','trigger')),
    definition_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    plugin_version nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    manifest_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    runtime_artifact_revision nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    runtime_user nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    preparation_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_schema_preparations_uq_1 UNIQUE NONCLUSTERED REFERENCES branes(id),
    intent_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CONSTRAINT plugin_record_schema_preparations_uq_2 UNIQUE NONCLUSTERED REFERENCES events(id),
    completion_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 REFERENCES events(id)
)
/
CREATE UNIQUE INDEX plugin_record_schema_preparations_settled ON plugin_record_schema_preparations(completion_event_id) WHERE completion_event_id IS NOT NULL
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal BIGINT NOT NULL CHECK(ordinal>=0),
    PRIMARY KEY NONCLUSTERED(request_digest,layout_digest),
    CONSTRAINT plugin_record_preparation_layouts_uq_1 UNIQUE NONCLUSTERED(request_digest,ordinal)
)
/
