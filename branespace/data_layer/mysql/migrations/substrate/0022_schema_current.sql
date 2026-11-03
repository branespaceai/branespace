-- Maintenance-owned current schema witness; canonical storage events remain authoritative.
CREATE TABLE core_schema_current (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    store_id VARCHAR(39) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(store_id) BETWEEN 1 AND 39),
    initialization_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(initialization_event_id) BETWEEN 1 AND 39),
    source_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(source_event_id) BETWEEN 1 AND 39),
    migration_digest VARCHAR(64) COLLATE utf8mb4_0900_bin CHECK (REGEXP_LIKE(migration_digest, '^[0-9a-f]{64}$', 'c')),
    migration_count BIGINT CHECK (migration_count BETWEEN 1 AND 9223372036854775807),
    terminal_version VARCHAR(40) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(terminal_version) BETWEEN 1 AND 40),
    terminal_checksum VARCHAR(64) COLLATE utf8mb4_0900_bin CHECK (REGEXP_LIKE(terminal_checksum, '^[0-9a-f]{64}$', 'c')),
    PRIMARY KEY (singleton),
    FOREIGN KEY (initialization_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (complete=0 OR (store_id IS NOT NULL AND initialization_event_id IS NOT NULL AND source_event_id IS NOT NULL AND migration_digest IS NOT NULL AND migration_count IS NOT NULL AND terminal_version IS NOT NULL AND terminal_checksum IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO core_schema_current (singleton,format_version,revision,complete) VALUES (1,1,0,0)
/
CREATE TRIGGER mysql_changed_17c199dade05ae53 BEFORE INSERT ON core_schema_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_5caec534d0c46bb8 BEFORE UPDATE ON core_schema_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f92649c10da6a592 BEFORE DELETE ON core_schema_current FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
