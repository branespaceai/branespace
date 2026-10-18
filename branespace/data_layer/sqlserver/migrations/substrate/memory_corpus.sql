-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    plugin_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_scope_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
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
    UNIQUE(scope_key,generation_pin,origin_job_id),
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
    UNIQUE(scope_key,observation_id),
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
    UNIQUE(scope_key,observation_id,proposition_ordinal),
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
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
)
/
CREATE TABLE memory_corpus_tombstones (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    memory_id NVARCHAR(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE,
    outcome NVARCHAR(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY NONCLUSTERED(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
)
/
CREATE TABLE memory_corpus_write_fences (
    scope_key NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL PRIMARY KEY NONCLUSTERED,
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL UNIQUE,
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
