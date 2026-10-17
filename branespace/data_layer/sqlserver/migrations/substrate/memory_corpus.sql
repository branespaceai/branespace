-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY NONCLUSTERED,
    plugin_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_scope_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
)
/
CREATE TABLE memory_corpus_observations (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    operation_binding_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2 NOT NULL,
    causal_exclusion_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    disposition NVARCHAR(8) COLLATE Latin1_General_100_BIN2 NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY NONCLUSTERED(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_generations (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2 NOT NULL,
    desired_settings_revision NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    origin_observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE TABLE memory_corpus_active (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY NONCLUSTERED,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_retentions (
    mutation_sequence BIGINT IDENTITY(1,1) PRIMARY KEY NONCLUSTERED,
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
)
/
CREATE TABLE memory_corpus_revisions (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    proposition_ordinal BIGINT NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text NVARCHAR(MAX) NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
)
/
CREATE TABLE memory_corpus_items (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    current_revision BIGINT NOT NULL,
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
)
/
CREATE TABLE memory_corpus_vectors (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    generation_pin NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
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
    action_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY NONCLUSTERED,
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    action_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    expected_revision BIGINT NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome NVARCHAR(24) COLLATE Latin1_General_100_BIN2 NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_tombstones (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2 NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL UNIQUE,
    outcome NVARCHAR(24) COLLATE Latin1_General_100_BIN2 NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
)
/
CREATE TABLE memory_corpus_write_fences (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY NONCLUSTERED,
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE,
    phase NVARCHAR(8) COLLATE Latin1_General_100_BIN2 NOT NULL CHECK(phase IN ('building','ready')),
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
