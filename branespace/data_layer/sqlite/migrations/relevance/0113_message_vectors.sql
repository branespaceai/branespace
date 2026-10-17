CREATE UNIQUE INDEX relevance_message_content_key ON conversation_relevance_messages(message_id,content_object_id);

-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
CREATE TABLE relevance_vector_spaces (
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

CREATE TABLE relevance_vector_generations (
    job_id TEXT PRIMARY KEY NOT NULL,
    space_digest TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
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
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
);

CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id);

CREATE TABLE relevance_message_lexical_terms (
    job_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    token TEXT NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (typeof(token)='text' AND length(token)=26 AND substr(token,1,2) IN ('u:','b:') AND substr(token,3) NOT GLOB '*[^0-9a-f]*'),
    CHECK (typeof(term_count)='integer' AND term_count BETWEEN 1 AND 32768)
);

CREATE TRIGGER relevance_lexical_immutable BEFORE UPDATE ON relevance_message_lexical_terms BEGIN SELECT RAISE(ABORT,'Lexical projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_vector_spaces BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_vector_generations BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors BEGIN SELECT RAISE(ABORT,'Vector projection facts are immutable'); END;

CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors
WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND length(NEW.vector_data)=s.dimensions*4)
BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;

-- Exact owner journal in selected storage; target/base descriptors belong to the parent Job.
CREATE TABLE relevance_projection_operation_journal (
    operation_id TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL,
    operation_digest TEXT NOT NULL UNIQUE,
    operation_kind TEXT NOT NULL,
    opening_acquisition_generation INTEGER NOT NULL,
    opening_checkpoint_revision INTEGER NOT NULL,
    opening_target_revision INTEGER NOT NULL,
    target_corpus_revision INTEGER NOT NULL,
    from_revision INTEGER NOT NULL,
    through_revision INTEGER NOT NULL,
    batch_digest TEXT,
    opened_at TEXT NOT NULL,
    execute_request_digest TEXT,
    recovery_request_digest TEXT,
    state TEXT NOT NULL,
    embedding_was_dispatched INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    response_payload TEXT,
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
    CHECK (response_payload IS NULL OR (json_valid(response_payload) AND json_type(response_payload)='object' AND length(response_payload)<=65536))
) STRICT;

CREATE TRIGGER relevance_journal_update_guard BEFORE UPDATE ON relevance_projection_operation_journal WHEN (OLD.operation_id<>NEW.operation_id OR OLD.job_id<>NEW.job_id OR OLD.operation_digest<>NEW.operation_digest OR OLD.operation_kind<>NEW.operation_kind OR OLD.opening_acquisition_generation<>NEW.opening_acquisition_generation OR OLD.opening_checkpoint_revision<>NEW.opening_checkpoint_revision OR OLD.opening_target_revision<>NEW.opening_target_revision OR OLD.target_corpus_revision<>NEW.target_corpus_revision OR OLD.from_revision<>NEW.from_revision OR OLD.through_revision<>NEW.through_revision OR COALESCE(OLD.batch_digest,'-')<>COALESCE(NEW.batch_digest,'-') OR OLD.opened_at<>NEW.opened_at OR COALESCE(OLD.execute_request_digest,'-')<>COALESCE(NEW.execute_request_digest,'-') OR NEW.revision<>OLD.revision+1 OR NOT ((OLD.state='reserved' AND NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (OLD.state='embedding_dispatched' AND NEW.state IN ('completed','effect_unresolved'))) OR (NEW.state<>'embedding_dispatched' AND NEW.embedding_was_dispatched<>OLD.embedding_was_dispatched)) BEGIN SELECT RAISE(ABORT,'Projection journal transition conflicts'); END;

CREATE TRIGGER relevance_journal_delete_guard BEFORE DELETE ON relevance_projection_operation_journal BEGIN SELECT RAISE(ABORT,'Projection journal history is retained'); END;

-- Explicit retirement is distinct from the retained uncertain operation.
CREATE TABLE relevance_projection_retirements (
    job_id TEXT NOT NULL PRIMARY KEY,
    request_digest TEXT NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(length(request_digest)=71 AND substr(request_digest,1,7)='sha256:' AND substr(request_digest,8) NOT GLOB '*[^0-9a-f]*')
) STRICT;

CREATE TRIGGER relevance_retirement_update_guard BEFORE UPDATE ON relevance_projection_retirements BEGIN SELECT RAISE(ABORT,'Projection retirement history is immutable'); END;

CREATE TRIGGER relevance_retirement_delete_guard BEFORE DELETE ON relevance_projection_retirements BEGIN SELECT RAISE(ABORT,'Projection retirement history is immutable'); END;

-- Publication progress is separate from Core checkpoint settlement and query promotion.
CREATE TABLE relevance_projection_generations (
    job_id TEXT NOT NULL PRIMARY KEY,
    base_job_id TEXT,
    created_operation_id TEXT NOT NULL,
    last_operation_id TEXT NOT NULL,
    state TEXT NOT NULL,
    indexed_through_revision INTEGER NOT NULL,
    inherited_state_materialized INTEGER NOT NULL,
    revision INTEGER NOT NULL,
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
) STRICT;

CREATE TRIGGER relevance_generation_update_guard BEFORE UPDATE ON relevance_projection_generations
WHEN (OLD.job_id<>NEW.job_id
    OR COALESCE(OLD.base_job_id,'-')<>COALESCE(NEW.base_job_id,'-')
    OR OLD.created_operation_id<>NEW.created_operation_id
    OR (OLD.state<>'building' AND NOT (OLD.state='ready' AND NEW.state='abandoned'
        AND EXISTS (SELECT 1 FROM relevance_projection_retirements r WHERE r.job_id=OLD.job_id)))
    OR NEW.revision<>OLD.revision+1
    OR NEW.indexed_through_revision<OLD.indexed_through_revision
    OR NEW.inherited_state_materialized<OLD.inherited_state_materialized)
BEGIN SELECT RAISE(ABORT,'Projection generation transition conflicts'); END;

CREATE TRIGGER relevance_generation_delete_guard BEFORE DELETE ON relevance_projection_generations
BEGIN SELECT RAISE(ABORT,'Projection generation history is retained'); END;

-- Rebuildable record/facet vectors; original source graphs remain canonical.
CREATE TABLE relevance_vector_facets (
    facet_digest TEXT PRIMARY KEY NOT NULL,
    source_plugin_id TEXT NOT NULL,
    facet_id TEXT NOT NULL,
    CHECK(length(facet_digest)=71 AND substr(facet_digest,1,7)='sha256:' AND substr(facet_digest,8) NOT GLOB '*[^0-9a-f]*')
) STRICT;

CREATE TABLE relevance_vector_generation_facets (
    job_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    PRIMARY KEY(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
) STRICT;

CREATE TABLE relevance_vector_record_versions (
    version_id TEXT PRIMARY KEY NOT NULL,
    record_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
) STRICT;

CREATE TABLE relevance_record_vectors (
    job_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE relevance_record_lexical_terms (
    job_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL,
    token TEXT NOT NULL,
    term_count INTEGER NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(typeof(token)='text' AND length(token)=26 AND substr(token,1,2) IN ('u:','b:') AND substr(token,3) NOT GLOB '*[^0-9a-f]*'),
    CHECK(term_count BETWEEN 1 AND 32768)
) STRICT;

CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id);

CREATE TRIGGER relevance_record_immutable_0 BEFORE UPDATE ON relevance_vector_facets BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TRIGGER relevance_record_immutable_1 BEFORE UPDATE ON relevance_vector_generation_facets BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TRIGGER relevance_record_immutable_2 BEFORE UPDATE ON relevance_vector_record_versions BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TRIGGER relevance_record_immutable_3 BEFORE UPDATE ON relevance_record_vectors BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TRIGGER relevance_record_immutable_4 BEFORE UPDATE ON relevance_record_lexical_terms BEGIN SELECT RAISE(ABORT,'Record vector facts are immutable'); END;

CREATE TRIGGER relevance_record_dimensions BEFORE INSERT ON relevance_record_vectors WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (SELECT 1 FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=NEW.job_id AND length(NEW.vector_data)=s.dimensions*4) BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;
