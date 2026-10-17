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
    origin_observation_id VARCHAR2(255 CHAR) NOT NULL,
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
