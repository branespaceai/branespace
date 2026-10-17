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
    origin_observation_id VARCHAR(255) NOT NULL,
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
