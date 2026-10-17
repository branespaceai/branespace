-- Plugin-private Memory meaning; selected database physical custody.
CREATE TABLE memory_corpus_scopes (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    plugin_id VARCHAR(512) NOT NULL,
    memory_scope_id VARCHAR(255) NOT NULL,
    write_revision BIGINT NOT NULL CHECK(write_revision>=0),
    UNIQUE(plugin_id,memory_scope_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_observations (
    scope_key VARCHAR(64) NOT NULL,
    observation_id VARCHAR(255) NOT NULL,
    operation_binding_digest VARCHAR(71) NOT NULL,
    causal_exclusion_id VARCHAR(255) NOT NULL,
    disposition VARCHAR(8) NOT NULL CHECK(disposition IN ('reserved','retained','declined')),
    PRIMARY KEY(scope_key,observation_id),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_generations (
    scope_key VARCHAR(64) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    space_digest VARCHAR(71) NOT NULL,
    desired_settings_revision VARCHAR(255) NOT NULL,
    origin_observation_id VARCHAR(255),
    origin_job_id VARCHAR(36),
    CHECK ((origin_observation_id IS NOT NULL AND origin_job_id IS NULL) OR (origin_observation_id IS NULL AND origin_job_id IS NOT NULL)),
    FOREIGN KEY(origin_job_id) REFERENCES jobs(id),
    UNIQUE(scope_key,generation_pin,origin_job_id),
    PRIMARY KEY(scope_key,generation_pin),
    FOREIGN KEY(scope_key,origin_observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_active (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    generation_pin VARCHAR(255) NOT NULL,
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_retentions (
    mutation_sequence BIGINT AUTO_INCREMENT PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    observation_id VARCHAR(255) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    proposition_count INTEGER NOT NULL CHECK(proposition_count BETWEEN 1 AND 8),
    UNIQUE(scope_key,observation_id),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_observations(scope_key,observation_id),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_revisions (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    observation_id VARCHAR(255) NOT NULL,
    proposition_ordinal BIGINT NOT NULL CHECK(proposition_ordinal BETWEEN 0 AND 7),
    proposition_text LONGTEXT NOT NULL,
    PRIMARY KEY(scope_key,memory_id,revision),
    UNIQUE(scope_key,observation_id,proposition_ordinal),
    FOREIGN KEY(scope_key,observation_id) REFERENCES memory_corpus_retentions(scope_key,observation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_items (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    current_revision BIGINT NOT NULL,
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,current_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_vectors (
    scope_key VARCHAR(64) NOT NULL,
    generation_pin VARCHAR(255) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    revision BIGINT NOT NULL,
    vector_data BLOB NOT NULL,
    PRIMARY KEY(scope_key,generation_pin,memory_id,revision),
    FOREIGN KEY(scope_key,generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,memory_id,revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX memory_corpus_retention_scan ON memory_corpus_retentions(scope_key,mutation_sequence)
/

CREATE TRIGGER memory_corpus_dimensions BEFORE INSERT ON memory_corpus_vectors FOR EACH ROW BEGIN IF NOT EXISTS(SELECT 1 FROM memory_corpus_generations g JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE g.scope_key=NEW.scope_key AND g.generation_pin=NEW.generation_pin AND OCTET_LENGTH(NEW.vector_data)=s.dimensions*4) THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory vector dimensions differ'; END IF; END
/
CREATE TRIGGER memory_corpus_immutable_0 BEFORE UPDATE ON memory_corpus_generations FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_1 BEFORE UPDATE ON memory_corpus_retentions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_2 BEFORE UPDATE ON memory_corpus_revisions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_3 BEFORE UPDATE ON memory_corpus_vectors FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TABLE memory_corpus_forget_actions (
    action_key VARCHAR(64) NOT NULL PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    action_id VARCHAR(36) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    expected_revision BIGINT NOT NULL CHECK(expected_revision BETWEEN 1 AND 9007199254740991),
    outcome VARCHAR(24) NOT NULL CHECK(outcome IN ('forgotten','already_forgotten','not_found','revision_conflict')),
    UNIQUE(action_key,scope_key,memory_id,expected_revision,outcome),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_tombstones (
    scope_key VARCHAR(64) NOT NULL,
    memory_id VARCHAR(255) NOT NULL,
    forgotten_revision BIGINT NOT NULL,
    action_key VARCHAR(64) NOT NULL UNIQUE,
    outcome VARCHAR(24) NOT NULL CHECK(outcome='forgotten'),
    PRIMARY KEY(scope_key,memory_id),
    FOREIGN KEY(scope_key,memory_id,forgotten_revision) REFERENCES memory_corpus_revisions(scope_key,memory_id,revision),
    FOREIGN KEY(action_key,scope_key,memory_id,forgotten_revision,outcome) REFERENCES memory_corpus_forget_actions(action_key,scope_key,memory_id,expected_revision,outcome)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE memory_corpus_write_fences (
    scope_key VARCHAR(64) NOT NULL PRIMARY KEY,
    job_id VARCHAR(36) NOT NULL UNIQUE,
    phase VARCHAR(8) NOT NULL CHECK(phase IN ('building','ready')),
    FOREIGN KEY(scope_key) REFERENCES memory_corpus_scopes(scope_key),
    FOREIGN KEY(job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER memory_corpus_immutable_4_update BEFORE UPDATE ON memory_corpus_forget_actions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_4_delete BEFORE DELETE ON memory_corpus_forget_actions FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_5_update BEFORE UPDATE ON memory_corpus_tombstones FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/
CREATE TRIGGER memory_corpus_immutable_5_delete BEFORE DELETE ON memory_corpus_tombstones FOR EACH ROW SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20024,MESSAGE_TEXT='Memory facts are immutable'
/

CREATE UNIQUE INDEX memory_corpus_generation_job ON memory_corpus_generations(origin_job_id)
/

CREATE TABLE memory_corpus_rebuilds (
    job_id VARCHAR(36) NOT NULL PRIMARY KEY,
    scope_key VARCHAR(64) NOT NULL,
    source_generation_pin VARCHAR(255) NOT NULL,
    target_generation_pin VARCHAR(255) NOT NULL,
    state VARCHAR(255) NOT NULL CHECK(state IN ('building','ready','promoted','abandoned')),
    source_high_water BIGINT NOT NULL CHECK(source_high_water>=0),
    checkpoint_sequence BIGINT NOT NULL CHECK(checkpoint_sequence>=0),
    last_memory_id VARCHAR(255),
    promotion_high_water BIGINT,
    CHECK(source_generation_pin<>target_generation_pin),
    CHECK((checkpoint_sequence=0 AND last_memory_id IS NULL) OR (checkpoint_sequence>0 AND last_memory_id IS NOT NULL)),
    CHECK((state='promoted' AND promotion_high_water IS NOT NULL AND promotion_high_water>=source_high_water AND promotion_high_water=checkpoint_sequence) OR (state<>'promoted' AND promotion_high_water IS NULL)),
    FOREIGN KEY(job_id) REFERENCES jobs(id),
    FOREIGN KEY(scope_key,source_generation_pin) REFERENCES memory_corpus_generations(scope_key,generation_pin),
    FOREIGN KEY(scope_key,target_generation_pin,job_id) REFERENCES memory_corpus_generations(scope_key,generation_pin,origin_job_id),
    FOREIGN KEY(scope_key,last_memory_id) REFERENCES memory_corpus_items(scope_key,memory_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/

CREATE TRIGGER memory_corpus_rebuild_guard BEFORE UPDATE ON memory_corpus_rebuilds FOR EACH ROW
BEGIN
    IF NEW.job_id<>OLD.job_id OR NEW.scope_key<>OLD.scope_key OR NEW.source_generation_pin<>OLD.source_generation_pin OR NEW.target_generation_pin<>OLD.target_generation_pin OR NEW.source_high_water<>OLD.source_high_water OR OLD.state IN ('promoted','abandoned') OR NOT ((OLD.state='building' AND NEW.state IN ('building','ready','abandoned')) OR (OLD.state='ready' AND NEW.state IN ('promoted','abandoned'))) OR NEW.checkpoint_sequence<OLD.checkpoint_sequence OR (OLD.state='ready' AND (NEW.checkpoint_sequence<>OLD.checkpoint_sequence OR COALESCE(NEW.last_memory_id,'-')<>COALESCE(OLD.last_memory_id,'-'))) OR (NEW.checkpoint_sequence=OLD.checkpoint_sequence AND OLD.last_memory_id IS NOT NULL AND (NEW.last_memory_id IS NULL OR NEW.last_memory_id<OLD.last_memory_id)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Memory rebuild transition conflicts'; END IF;
END
/
CREATE TRIGGER memory_corpus_rebuild_no_delete BEFORE DELETE ON memory_corpus_rebuilds FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Memory rebuild receipt is retained'
/
