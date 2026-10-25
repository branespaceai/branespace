ALTER TABLE conversation_relevance_messages ADD CONSTRAINT relevance_message_content_key UNIQUE(message_id,content_object_id)
/
-- Text-vector custody: exact bytes, normalized descriptors, and same-database references.
-- Operator-owned projection of entered/settled online DDL in the existing Job/event history.
CREATE TABLE relevance_native_vector_layouts (
    job_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    request_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(REGEXP_LIKE(request_digest,'^sha256:[0-9a-f]{64}$','c'))
)
/
CREATE TABLE relevance_native_vector_steps (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    step VARCHAR2(8 CHAR) NOT NULL,
    intent_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    completion_event_id VARCHAR2(36 CHAR) UNIQUE,
    PRIMARY KEY(job_id,step),
    FOREIGN KEY(job_id) REFERENCES relevance_native_vector_layouts(job_id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id),
    CHECK(step IN ('table','grant','index','retire')),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
)
/
-- The restricted runtime can inspect only completed adapter-owned indexes.
-- The owner evaluates metadata; no catalog-wide role, SQL argument or DDL is exposed.
CREATE VIEW relevance_vector_index_metadata BEQUEATH DEFINER AS
SELECT job_id,
    DBMS_METADATA.GET_DDL('VECTOR_INDEX',
        'BNV_' || SUBSTR(RAWTOHEX(STANDARD_HASH(job_id,'SHA256')),1,24) || '_A') AS definition
FROM relevance_native_vector_steps s
WHERE step='index' AND completion_event_id IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM relevance_native_vector_steps r WHERE r.job_id=s.job_id AND r.step='retire')
WITH READ ONLY
/
CREATE TABLE relevance_vector_spaces (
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
CREATE TABLE relevance_vector_generations (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY NOT NULL,
    space_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY (job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY (space_digest) REFERENCES relevance_vector_spaces(space_digest)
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
    vector_data VECTOR(*, FLOAT32) NOT NULL,
    PRIMARY KEY (job_id,message_id),
    FOREIGN KEY (job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY (message_id) REFERENCES relevance_vector_message_versions(message_id) ON DELETE CASCADE
)
/
CREATE INDEX relevance_message_vector_source ON relevance_message_vectors(message_id)
/
CREATE TRIGGER relevance_vector_immutable_0 BEFORE UPDATE ON relevance_vector_spaces BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_1 BEFORE UPDATE ON relevance_vector_generations BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_2 BEFORE UPDATE ON relevance_vector_message_versions BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_immutable_3 BEFORE UPDATE ON relevance_message_vectors BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
CREATE TRIGGER relevance_vector_dimensions BEFORE INSERT ON relevance_message_vectors FOR EACH ROW
DECLARE matches NUMBER; BEGIN
    SELECT COUNT(*) INTO matches FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=:NEW.job_id AND VECTOR_DIMENSION_COUNT(:NEW.vector_data)=s.dimensions;
    IF matches<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector dimensions differ'); END IF;
END;
/
CREATE TABLE relevance_message_lexical_terms (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    message_id VARCHAR2(36 CHAR) NOT NULL,
    token VARCHAR2(26 CHAR) NOT NULL,
    term_count NUMBER(10) NOT NULL,
    PRIMARY KEY (job_id,message_id,token),
    FOREIGN KEY (job_id,message_id) REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE,
    CHECK (LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c')),
    CHECK (term_count BETWEEN 1 AND 32768)
)
/
CREATE TRIGGER relevance_lexical_immutable BEFORE UPDATE ON relevance_message_lexical_terms BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector projection facts are immutable'); END;
/
-- Exact owner journal in selected storage; target/base descriptors belong to the parent Job.
CREATE TABLE relevance_projection_operation_journal (
    operation_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    job_id VARCHAR2(36 CHAR) NOT NULL,
    operation_digest VARCHAR2(71 CHAR) NOT NULL UNIQUE,
    operation_kind VARCHAR2(12 CHAR) NOT NULL,
    opening_acquisition_generation NUMBER(19) NOT NULL,
    opening_checkpoint_revision NUMBER(19) NOT NULL,
    opening_target_revision NUMBER(19) NOT NULL,
    target_corpus_revision NUMBER(19) NOT NULL,
    from_revision NUMBER(19) NOT NULL,
    through_revision NUMBER(19) NOT NULL,
    batch_digest VARCHAR2(71 CHAR),
    opened_at VARCHAR2(64 CHAR) NOT NULL,
    execute_request_digest VARCHAR2(71 CHAR),
    recovery_request_digest VARCHAR2(71 CHAR),
    state VARCHAR2(24 CHAR) NOT NULL,
    embedding_was_dispatched NUMBER(19) NOT NULL,
    revision NUMBER(19) NOT NULL,
    response_payload CLOB,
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
    CHECK (response_payload IS NULL OR (response_payload IS JSON STRICT WITH UNIQUE KEYS))
)
/
CREATE TRIGGER relevance_journal_guard BEFORE UPDATE OR DELETE ON relevance_projection_operation_journal FOR EACH ROW BEGIN IF DELETING THEN RAISE_APPLICATION_ERROR(-20025,'Projection journal history is retained'); END IF; IF (:OLD.operation_id<>:NEW.operation_id OR :OLD.job_id<>:NEW.job_id OR :OLD.operation_digest<>:NEW.operation_digest OR :OLD.operation_kind<>:NEW.operation_kind OR :OLD.opening_acquisition_generation<>:NEW.opening_acquisition_generation OR :OLD.opening_checkpoint_revision<>:NEW.opening_checkpoint_revision OR :OLD.opening_target_revision<>:NEW.opening_target_revision OR :OLD.target_corpus_revision<>:NEW.target_corpus_revision OR :OLD.from_revision<>:NEW.from_revision OR :OLD.through_revision<>:NEW.through_revision OR COALESCE(:OLD.batch_digest,'-')<>COALESCE(:NEW.batch_digest,'-') OR :OLD.opened_at<>:NEW.opened_at OR COALESCE(:OLD.execute_request_digest,'-')<>COALESCE(:NEW.execute_request_digest,'-') OR :NEW.revision<>:OLD.revision+1 OR NOT ((:OLD.state='reserved' AND :NEW.state IN ('embedding_dispatched','completed','aborted','effect_unresolved')) OR (:OLD.state='embedding_dispatched' AND :NEW.state IN ('completed','effect_unresolved'))) OR (:NEW.state<>'embedding_dispatched' AND :NEW.embedding_was_dispatched<>:OLD.embedding_was_dispatched)) THEN RAISE_APPLICATION_ERROR(-20025,'Projection journal transition conflicts'); END IF; END;
/
-- Explicit retirement is distinct from the retained uncertain operation.
CREATE TABLE relevance_projection_retirements (
    job_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    request_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    CHECK(REGEXP_LIKE(request_digest,'^sha256:[0-9a-f]{64}$','c'))
)
/
CREATE TRIGGER relevance_retirement_guard BEFORE UPDATE OR DELETE ON relevance_projection_retirements
FOR EACH ROW BEGIN RAISE_APPLICATION_ERROR(-20026,'Projection retirement history is immutable'); END;
/
-- Publication progress is separate from Core checkpoint settlement and query promotion.
CREATE TABLE relevance_projection_generations (
    job_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    base_job_id VARCHAR2(36 CHAR),
    created_operation_id VARCHAR2(36 CHAR) NOT NULL,
    last_operation_id VARCHAR2(36 CHAR) NOT NULL,
    state VARCHAR2(12 CHAR) NOT NULL,
    indexed_through_revision NUMBER(19) NOT NULL,
    inherited_state_materialized NUMBER(19) NOT NULL,
    revision NUMBER(19) NOT NULL,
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
CREATE TRIGGER relevance_generation_guard BEFORE UPDATE OR DELETE ON relevance_projection_generations
FOR EACH ROW DECLARE retirement_count NUMBER; BEGIN
    SELECT COUNT(*) INTO retirement_count FROM relevance_projection_retirements WHERE job_id=:OLD.job_id;
    IF DELETING THEN RAISE_APPLICATION_ERROR(-20026,'Projection generation history is retained'); END IF;
    IF (:OLD.job_id<>:NEW.job_id
    OR COALESCE(:OLD.base_job_id,'-')<>COALESCE(:NEW.base_job_id,'-')
    OR :OLD.created_operation_id<>:NEW.created_operation_id
    OR (:OLD.state<>'building' AND NOT (:OLD.state='ready' AND :NEW.state='abandoned' AND retirement_count=1))
    OR :NEW.revision<>:OLD.revision+1
    OR :NEW.indexed_through_revision<:OLD.indexed_through_revision
    OR :NEW.inherited_state_materialized<:OLD.inherited_state_materialized) THEN RAISE_APPLICATION_ERROR(-20026,'Projection generation transition conflicts'); END IF;
END;
/
-- Rebuildable record/facet vectors; original source graphs remain canonical.
CREATE TABLE relevance_vector_facets (
    facet_digest VARCHAR2(71 CHAR) PRIMARY KEY NOT NULL,
    source_plugin_id CLOB NOT NULL,
    facet_id CLOB NOT NULL,
    CHECK(REGEXP_LIKE(facet_digest,'^sha256:[0-9a-f]{64}$','c'))
)
/
CREATE TABLE relevance_vector_generation_facets (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL,
    PRIMARY KEY(job_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_vector_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest)
)
/
CREATE TABLE relevance_vector_record_versions (
    version_id VARCHAR2(36 CHAR) PRIMARY KEY NOT NULL,
    record_id VARCHAR2(36 CHAR) NOT NULL,
    content_object_id VARCHAR2(64 CHAR) NOT NULL,
    FOREIGN KEY(record_id) REFERENCES branes(id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE,
    CHECK(version_id<>record_id)
)
/
CREATE TABLE relevance_record_vectors (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    version_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL,
    vector_data VECTOR(*, FLOAT32) NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest),
    FOREIGN KEY(job_id,facet_digest) REFERENCES relevance_vector_generation_facets(job_id,facet_digest),
    FOREIGN KEY(version_id) REFERENCES relevance_vector_record_versions(version_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_record_lexical_terms (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    version_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL,
    token VARCHAR2(26 CHAR) NOT NULL,
    term_count NUMBER(10) NOT NULL,
    PRIMARY KEY(job_id,version_id,facet_digest,token),
    FOREIGN KEY(job_id,version_id,facet_digest) REFERENCES relevance_record_vectors(job_id,version_id,facet_digest) ON DELETE CASCADE,
    CHECK(LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c')),
    CHECK(term_count BETWEEN 1 AND 32768)
)
/
CREATE INDEX relevance_record_vector_source ON relevance_record_vectors(version_id)
/
CREATE TRIGGER relevance_record_immutable_0 BEFORE UPDATE ON relevance_vector_facets BEGIN RAISE_APPLICATION_ERROR(-20024,'Record vector facts are immutable'); END;
/
CREATE TRIGGER relevance_record_immutable_1 BEFORE UPDATE ON relevance_vector_generation_facets BEGIN RAISE_APPLICATION_ERROR(-20024,'Record vector facts are immutable'); END;
/
CREATE TRIGGER relevance_record_immutable_2 BEFORE UPDATE ON relevance_vector_record_versions BEGIN RAISE_APPLICATION_ERROR(-20024,'Record vector facts are immutable'); END;
/
CREATE TRIGGER relevance_record_immutable_3 BEFORE UPDATE ON relevance_record_vectors BEGIN RAISE_APPLICATION_ERROR(-20024,'Record vector facts are immutable'); END;
/
CREATE TRIGGER relevance_record_immutable_4 BEFORE UPDATE ON relevance_record_lexical_terms BEGIN RAISE_APPLICATION_ERROR(-20024,'Record vector facts are immutable'); END;
/
CREATE TRIGGER relevance_record_dimensions BEFORE INSERT ON relevance_record_vectors FOR EACH ROW DECLARE matches NUMBER; BEGIN SELECT COUNT(*) INTO matches FROM relevance_vector_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.job_id=:NEW.job_id AND VECTOR_DIMENSION_COUNT(:NEW.vector_data)=s.dimensions; IF matches<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector dimensions differ'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_D3AC2575A0F1 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_MESSAGE_LEXICAL_TERMS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_ACCFD5395D28 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_MESSAGE_VECTORS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_784A535B09F7 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_VECTOR_LAYOUTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_4748219EC5A1 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_VECTOR_STEPS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_98D87E6089E7 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_PROJECTION_GENERATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_65B046719586 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_PROJECTION_OPERATION_JOURNAL BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_9914FA4FFDC8 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_PROJECTION_RETIREMENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_935F93CB3C25 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_RECORD_LEXICAL_TERMS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_737F60202AE3 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_RECORD_VECTORS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_FBC13E4D1C97 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_FACETS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_D41A6CF4B4C5 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_GENERATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_CF190BA42701 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_GENERATION_FACETS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_8AD45854F26A BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_MESSAGE_VERSIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_696E457ED021 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_RECORD_VERSIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A6AA50C86BE2 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_SPACES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key VARCHAR2(64 CHAR) NOT NULL PRIMARY KEY,
    plugin_id VARCHAR2(512 CHAR) NOT NULL,
    memory_scope_id VARCHAR2(255 CHAR) NOT NULL,
    write_revision NUMBER(19) NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
)
/
CREATE TABLE memory_corpus_observations (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    observation_id VARCHAR2(255 CHAR) NOT NULL,
    operation_binding_digest VARCHAR2(71 CHAR) NOT NULL,
    causal_exclusion_id VARCHAR2(255 CHAR) NOT NULL,
    disposition VARCHAR2(8 CHAR) NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_generations (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    generation_pin VARCHAR2(255 CHAR) NOT NULL,
    space_digest VARCHAR2(71 CHAR) NOT NULL,
    desired_settings_revision VARCHAR2(255 CHAR) NOT NULL,
    origin_observation_id VARCHAR2(255 CHAR),
    origin_job_id VARCHAR2(36 BYTE),
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE TABLE memory_corpus_active (
    scope_key VARCHAR2(64 CHAR) NOT NULL PRIMARY KEY,
    generation_pin VARCHAR2(255 CHAR) NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_retentions (
    mutation_sequence NUMBER(19) GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    observation_id VARCHAR2(255 CHAR) NOT NULL,
    generation_pin VARCHAR2(255 CHAR) NOT NULL,
    proposition_count NUMBER(2) NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_revisions (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    memory_id VARCHAR2(255 CHAR) NOT NULL,
    revision NUMBER(19) NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id VARCHAR2(255 CHAR) NOT NULL,
    proposition_ordinal NUMBER(19) NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text CLOB NOT NULL,
    PRIMARY KEY(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
)
/
CREATE TABLE memory_corpus_items (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    memory_id VARCHAR2(255 CHAR) NOT NULL,
    current_revision NUMBER(19) NOT NULL,
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
)
/
CREATE TABLE memory_corpus_vectors (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    generation_pin VARCHAR2(255 CHAR) NOT NULL,
    memory_id VARCHAR2(255 CHAR) NOT NULL,
    revision NUMBER(19) NOT NULL,
    vector_data VECTOR(*,FLOAT32) NOT NULL,
    PRIMARY KEY(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
)
/
CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence)
/
CREATE TRIGGER memory_corpus_dimensions BEFORE INSERT ON memory_corpus_vectors FOR EACH ROW DECLARE matches NUMBER; BEGIN SELECT COUNT(*) INTO matches FROM memory_corpus_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.scope_key=:NEW.scope_key AND g.generation_pin=:NEW.generation_pin AND VECTOR_DIMENSION_COUNT(:NEW.vector_data)=s.dimensions; IF matches<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Memory vector dimensions differ'); END IF; END;
/
CREATE TRIGGER memory_corpus_immutable_0 BEFORE UPDATE ON memory_corpus_generations BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE TRIGGER memory_corpus_immutable_1 BEFORE UPDATE ON memory_corpus_retentions BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE TRIGGER memory_corpus_immutable_2 BEFORE UPDATE ON memory_corpus_revisions BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE TRIGGER memory_corpus_immutable_3 BEFORE UPDATE ON memory_corpus_vectors BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE TABLE memory_corpus_forget_actions (
    action_key VARCHAR2(64 CHAR) NOT NULL PRIMARY KEY,
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    action_id VARCHAR2(36 CHAR) NOT NULL,
    memory_id VARCHAR2(255 CHAR) NOT NULL,
    expected_revision NUMBER(19) NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome VARCHAR2(24 CHAR) NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_tombstones (
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    memory_id VARCHAR2(255 CHAR) NOT NULL,
    forgotten_revision NUMBER(19) NOT NULL,
    action_key VARCHAR2(64 CHAR) NOT NULL UNIQUE,
    outcome VARCHAR2(24 CHAR) NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
)
/
CREATE TABLE memory_corpus_write_fences (
    scope_key VARCHAR2(64 CHAR) NOT NULL PRIMARY KEY,
    job_id VARCHAR2(36 BYTE) NOT NULL UNIQUE,
    phase VARCHAR2(8 CHAR) NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
)
/
CREATE OR REPLACE TRIGGER memory_corpus_immutable_4_update BEFORE UPDATE ON memory_corpus_forget_actions BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE OR REPLACE TRIGGER memory_corpus_immutable_4_delete BEFORE DELETE ON memory_corpus_forget_actions BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE OR REPLACE TRIGGER memory_corpus_immutable_5_update BEFORE UPDATE ON memory_corpus_tombstones BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE OR REPLACE TRIGGER memory_corpus_immutable_5_delete BEFORE DELETE ON memory_corpus_tombstones BEGIN RAISE_APPLICATION_ERROR(-20024,'Memory facts are immutable'); END;
/
CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id)
/
CREATE TABLE memory_corpus_rebuilds (
    job_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    source_generation_pin VARCHAR2(255 CHAR) NOT NULL,
    target_generation_pin VARCHAR2(255 CHAR) NOT NULL,
    state VARCHAR2(255 CHAR) NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water NUMBER(19) NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence NUMBER(19) NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id VARCHAR2(255 CHAR),
    promotion_high_water NUMBER(19),
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
)
/
CREATE OR REPLACE TRIGGER memory_corpus_rebuild_guard BEFORE UPDATE OR DELETE ON memory_corpus_rebuilds FOR EACH ROW
BEGIN
    IF DELETING THEN RAISE_APPLICATION_ERROR(-20001,'Memory rebuild receipt is retained'); END IF;
    IF :NEW.job_id<>:OLD.job_id OR :NEW.scope_key<>:OLD.scope_key OR :NEW.source_generation_pin<>:OLD.source_generation_pin OR :NEW.target_generation_pin<>:OLD.target_generation_pin OR :NEW.source_high_water<>:OLD.source_high_water OR :OLD.state IN ('promoted','abandoned') OR NOT ((:OLD.state='building' AND :NEW.state IN ('building','ready','abandoned')) OR (:OLD.state='ready' AND :NEW.state IN ('promoted','abandoned'))) OR :NEW.checkpoint_sequence<:OLD.checkpoint_sequence OR (:OLD.state='ready' AND (:NEW.checkpoint_sequence<>:OLD.checkpoint_sequence OR COALESCE(:NEW.last_memory_id,'-')<>COALESCE(:OLD.last_memory_id,'-'))) OR (:NEW.checkpoint_sequence=:OLD.checkpoint_sequence AND :OLD.last_memory_id IS NOT NULL AND (:NEW.last_memory_id IS NULL OR :NEW.last_memory_id<:OLD.last_memory_id)) THEN RAISE_APPLICATION_ERROR(-20001,'Memory rebuild transition conflicts'); END IF;
END;
/
-- Operator-only DDL intent; all owners and generation coordinates remain in the referenced rebuild.
CREATE TABLE memory_native_vector_layouts (
    job_id VARCHAR2(36 BYTE) NOT NULL PRIMARY KEY,
    request_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY(job_id) REFERENCES memory_revectorization_job_authorizations(job_id),
    FOREIGN KEY(job_id) REFERENCES memory_corpus_rebuilds(job_id),
    CHECK(REGEXP_LIKE(request_digest,'^sha256:[0-9a-f]{64}$','c'))
)
/
CREATE TABLE memory_native_vector_steps (
    job_id VARCHAR2(36 BYTE) NOT NULL,
    step VARCHAR2(8 CHAR) NOT NULL CHECK(step IN ('table','grant','index')),
    intent_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    completion_event_id VARCHAR2(36 CHAR) UNIQUE,
    PRIMARY KEY(job_id,step),
    FOREIGN KEY(job_id) REFERENCES memory_native_vector_layouts(job_id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
)
/
CREATE TABLE memory_initial_vector_origins (
    operation_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    intent_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    scope_key VARCHAR2(64 CHAR) NOT NULL,
    observation_id VARCHAR2(255 CHAR) NOT NULL,
    generation_pin VARCHAR2(255 CHAR) NOT NULL,
    space_digest VARCHAR2(71 CHAR) NOT NULL,
    desired_settings_revision VARCHAR2(255 CHAR) NOT NULL,
    UNIQUE(scope_key,observation_id),
    UNIQUE(scope_key,generation_pin),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE TABLE memory_initial_vector_layouts (
    operation_id VARCHAR2(36 CHAR) NOT NULL PRIMARY KEY,
    request_digest VARCHAR2(71 CHAR) NOT NULL,
    FOREIGN KEY(operation_id) REFERENCES memory_initial_vector_origins(operation_id),
    CHECK(REGEXP_LIKE(request_digest,'^sha256:[0-9a-f]{64}$','c'))
)
/
CREATE TABLE memory_initial_vector_steps (
    operation_id VARCHAR2(36 CHAR) NOT NULL,
    step VARCHAR2(8 CHAR) NOT NULL CHECK(step IN ('table','grant','index')),
    intent_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE,
    completion_event_id VARCHAR2(36 CHAR) UNIQUE,
    PRIMARY KEY(operation_id,step),
    FOREIGN KEY(operation_id) REFERENCES memory_initial_vector_layouts(operation_id),
    FOREIGN KEY(intent_event_id) REFERENCES events(id),
    FOREIGN KEY(completion_event_id) REFERENCES events(id),
    CHECK(completion_event_id IS NULL OR completion_event_id<>intent_event_id)
)
/
-- Expose exact completed Memory index definitions without catalog-wide privileges.
CREATE VIEW memory_vector_index_metadata BEQUEATH DEFINER AS
SELECT layout_id,origin_kind,
    DBMS_METADATA.GET_DDL('VECTOR_INDEX',
        table_prefix || SUBSTR(RAWTOHEX(STANDARD_HASH(layout_id,'SHA256')),1,24) || '_A') AS definition
FROM (
    SELECT job_id AS layout_id,'rebuild' AS origin_kind,'BMV_' AS table_prefix
    FROM memory_native_vector_steps WHERE step='index' AND completion_event_id IS NOT NULL
    UNION ALL
    SELECT operation_id AS layout_id,'initial' AS origin_kind,'BMO_' AS table_prefix
    FROM memory_initial_vector_steps WHERE step='index' AND completion_event_id IS NOT NULL
)
WITH READ ONLY
/
CREATE TRIGGER ORACLE_CHANGED_D21B010F379A BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_ACTIVE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_95C0ED6387A5 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_FORGET_ACTIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A76B2E318F75 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_GENERATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_55274563C85C BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_ITEMS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_6C44E5A57EC3 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_OBSERVATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_0DCA43EE84AA BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_REBUILDS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_F242D05BB610 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_RETENTIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_620A1549AEB8 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_REVISIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_BE26A3868B46 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_SCOPES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A2367E6ABD46 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_TOMBSTONES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A72263FF3F33 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_VECTORS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_F51FAC6C58EF BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_CORPUS_WRITE_FENCES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_321188DAC3A2 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_INITIAL_VECTOR_LAYOUTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_817AB085D31C BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_INITIAL_VECTOR_ORIGINS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_58C90CA29904 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_INITIAL_VECTOR_STEPS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A0A672AE6F28 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_NATIVE_VECTOR_LAYOUTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_2412F36A0239 BEFORE INSERT OR UPDATE OR DELETE ON MEMORY_NATIVE_VECTOR_STEPS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
-- Native field preparation is operator-owned; facts remain canonical events.
CREATE TABLE plugin_record_field_layouts (
    layout_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    type_key RAW(32) NOT NULL UNIQUE,
    declaring_plugin_id CLOB NOT NULL,
    record_type_id CLOB NOT NULL,
    declaration_digest VARCHAR2(71 BYTE) NOT NULL,
    compiler_id VARCHAR2(128 BYTE) NOT NULL,
    root_table VARCHAR2(128 BYTE) NOT NULL UNIQUE,
    runtime_user VARCHAR2(128 BYTE) NOT NULL,
    layout_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id)
)
/
CREATE TABLE plugin_record_field_objects (
    layout_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal NUMBER(5) NOT NULL CHECK (ordinal>=0),
    object_name VARCHAR2(128 BYTE) NOT NULL UNIQUE,
    object_kind VARCHAR2(7 BYTE) NOT NULL CHECK (object_kind IN ('table','trigger')),
    definition_digest VARCHAR2(71 BYTE) NOT NULL,
    PRIMARY KEY (layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_field_steps (
    layout_digest VARCHAR2(71 BYTE) NOT NULL,
    ordinal NUMBER(5) NOT NULL,
    step VARCHAR2(6 BYTE) NOT NULL CHECK (step IN ('object','grant')),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id),
    PRIMARY KEY (layout_digest,ordinal,step),
    FOREIGN KEY (layout_digest,ordinal) REFERENCES plugin_record_field_objects(layout_digest,ordinal)
)
/
CREATE TABLE plugin_record_schema_preparations (
    request_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    declaring_plugin_id CLOB NOT NULL,
    plugin_version CLOB NOT NULL,
    manifest_digest VARCHAR2(71 BYTE) NOT NULL,
    runtime_artifact_revision VARCHAR2(71 BYTE),
    runtime_user VARCHAR2(128 BYTE) NOT NULL,
    preparation_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id VARCHAR2(512 CHAR) UNIQUE REFERENCES events(id)
)
/
CREATE TABLE plugin_record_preparation_layouts (
    request_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest VARCHAR2(71 BYTE) NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal NUMBER(5) NOT NULL CHECK (ordinal>=0),
    PRIMARY KEY (request_digest,layout_digest),
    UNIQUE (request_digest,ordinal)
)
/
-- Only recorded triggers can be inspected; no dictionary-wide privilege.
CREATE VIEW plugin_record_object_metadata BEQUEATH DEFINER AS
SELECT object_name,DBMS_METADATA.GET_XML('TRIGGER',object_name) AS definition
FROM plugin_record_field_objects WHERE object_kind='trigger'
WITH READ ONLY
/
CREATE TRIGGER ORACLE_CHANGED_0D75EDD93A45 BEFORE INSERT OR UPDATE OR DELETE ON PLUGIN_RECORD_FIELD_LAYOUTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_08564228E818 BEFORE INSERT OR UPDATE OR DELETE ON PLUGIN_RECORD_FIELD_OBJECTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A873853C4114 BEFORE INSERT OR UPDATE OR DELETE ON PLUGIN_RECORD_FIELD_STEPS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_8CC82AB2E6A5 BEFORE INSERT OR UPDATE OR DELETE ON PLUGIN_RECORD_PREPARATION_LAYOUTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_EEB17CA729D4 BEFORE INSERT OR UPDATE OR DELETE ON PLUGIN_RECORD_SCHEMA_PREPARATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
