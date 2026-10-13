-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE plugin_domain_record_current (
    storage_key BINARY(32) PRIMARY KEY,
    declaring_plugin_id LONGTEXT NOT NULL,
    record_type_id LONGTEXT NOT NULL,
    record_id VARCHAR(512) NOT NULL,
    declaration_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type LONGTEXT NOT NULL,
    version_brane_type LONGTEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id VARCHAR(512) NOT NULL UNIQUE,
    content_object_id VARCHAR(64) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state VARCHAR(10) NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label LONGTEXT NOT NULL,
    summary LONGTEXT NOT NULL,
    semantic_text LONGTEXT NOT NULL,
    created_event_id VARCHAR(512) NOT NULL,
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence>0),
    created_event_at LONGTEXT NOT NULL,
    changed_event_id VARCHAR(512) NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    changed_event_at LONGTEXT NOT NULL,
    CHECK (changed_event_sequence>=created_event_sequence),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current (lifecycle_state,
    changed_event_sequence DESC,
    record_id)
/
CREATE TRIGGER domain_record_current_shape_ins BEFORE INSERT ON plugin_domain_record_current FOR EACH ROW
BEGIN
    IF (NEW.declaring_plugin_id IS NULL OR CHAR_LENGTH(NEW.declaring_plugin_id)=0 OR STRCMP(NEW.declaring_plugin_id,TRIM(NEW.declaring_plugin_id))<>0)
        OR (NEW.record_type_id IS NULL OR CHAR_LENGTH(NEW.record_type_id)=0 OR STRCMP(NEW.record_type_id,TRIM(NEW.record_type_id))<>0)
        OR (NEW.stable_brane_type IS NULL OR CHAR_LENGTH(NEW.stable_brane_type)=0 OR STRCMP(NEW.stable_brane_type,TRIM(NEW.stable_brane_type))<>0)
        OR (NEW.version_brane_type IS NULL OR CHAR_LENGTH(NEW.version_brane_type)=0 OR STRCMP(NEW.version_brane_type,TRIM(NEW.version_brane_type))<>0)
        OR (NEW.created_event_at IS NULL OR CHAR_LENGTH(NEW.created_event_at)=0 OR STRCMP(NEW.created_event_at,TRIM(NEW.created_event_at))<>0)
        OR (NEW.changed_event_at IS NULL OR CHAR_LENGTH(NEW.changed_event_at)=0 OR STRCMP(NEW.changed_event_at,TRIM(NEW.changed_event_at))<>0)
        OR (NEW.label IS NULL OR OCTET_LENGTH(NEW.label) NOT BETWEEN 1 AND 4096)
        OR (NEW.summary IS NULL OR OCTET_LENGTH(NEW.summary)>4096)
        OR (NEW.semantic_text IS NULL OR OCTET_LENGTH(NEW.semantic_text)>2048) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Domain record text is invalid or exceeds its bound';
    END IF;
END
/
CREATE TRIGGER domain_record_current_shape_upd BEFORE UPDATE ON plugin_domain_record_current FOR EACH ROW
BEGIN
    IF (NEW.declaring_plugin_id IS NULL OR CHAR_LENGTH(NEW.declaring_plugin_id)=0 OR STRCMP(NEW.declaring_plugin_id,TRIM(NEW.declaring_plugin_id))<>0)
        OR (NEW.record_type_id IS NULL OR CHAR_LENGTH(NEW.record_type_id)=0 OR STRCMP(NEW.record_type_id,TRIM(NEW.record_type_id))<>0)
        OR (NEW.stable_brane_type IS NULL OR CHAR_LENGTH(NEW.stable_brane_type)=0 OR STRCMP(NEW.stable_brane_type,TRIM(NEW.stable_brane_type))<>0)
        OR (NEW.version_brane_type IS NULL OR CHAR_LENGTH(NEW.version_brane_type)=0 OR STRCMP(NEW.version_brane_type,TRIM(NEW.version_brane_type))<>0)
        OR (NEW.created_event_at IS NULL OR CHAR_LENGTH(NEW.created_event_at)=0 OR STRCMP(NEW.created_event_at,TRIM(NEW.created_event_at))<>0)
        OR (NEW.changed_event_at IS NULL OR CHAR_LENGTH(NEW.changed_event_at)=0 OR STRCMP(NEW.changed_event_at,TRIM(NEW.changed_event_at))<>0)
        OR (NEW.label IS NULL OR OCTET_LENGTH(NEW.label) NOT BETWEEN 1 AND 4096)
        OR (NEW.summary IS NULL OR OCTET_LENGTH(NEW.summary)>4096)
        OR (NEW.semantic_text IS NULL OR OCTET_LENGTH(NEW.semantic_text)>2048) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025,MESSAGE_TEXT='Domain record text is invalid or exceeds its bound';
    END IF;
END
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL UNIQUE CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER domain_record_corpus_events_guard_ins BEFORE INSERT ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT TRUE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
CREATE TRIGGER domain_record_corpus_events_guard_upd BEFORE UPDATE ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
CREATE TRIGGER domain_record_corpus_events_guard_del BEFORE DELETE ON plugin_domain_record_corpus_events FOR EACH ROW
BEGIN
DECLARE valid BIGINT;

    IF NOT FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mappings are immutable'; END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=OLD.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026,MESSAGE_TEXT='Domain record corpus mapping requires its canonical event'; END IF;
END
/
