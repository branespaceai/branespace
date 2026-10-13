-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE core_write_serialization (
    singleton TINYINT PRIMARY KEY CHECK (singleton = 1),
    event_head BIGINT NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence BIGINT NOT NULL DEFAULT 0 PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id VARCHAR(512) NOT NULL UNIQUE CHECK (id = TRIM(id)),
    event_type VARCHAR(512) NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id VARCHAR(512) CHECK (actor_id = TRIM(actor_id)),
    source VARCHAR(512) NOT NULL CHECK (source = TRIM(source)),
    payload_json LONGTEXT NOT NULL CHECK (JSON_VALID(payload_json)=1),
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX events_event_type_idx ON events (event_type)
/
CREATE TRIGGER events_order_insert BEFORE INSERT ON events FOR EACH ROW
BEGIN
    UPDATE core_write_serialization SET event_head = event_head + 1
        WHERE singleton = 1;
    IF ROW_COUNT() != 1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20001,MESSAGE_TEXT='Core event ordering is unavailable';
    END IF;
    SET NEW.sequence=(SELECT event_head FROM core_write_serialization WHERE singleton=1);
END
/
CREATE TRIGGER events_append_only_upd BEFORE UPDATE ON events FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20002,MESSAGE_TEXT='Events are append-only';
END
/
CREATE TRIGGER events_append_only_del BEFORE DELETE ON events FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20002,MESSAGE_TEXT='Events are append-only';
END
/
CREATE TABLE branes (
    id VARCHAR(512) PRIMARY KEY CHECK (id = TRIM(id)),
    brane_type VARCHAR(512) NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id VARCHAR(512) NOT NULL,
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX branes_type_created_idx ON branes (brane_type,
    created_at)
/
CREATE TABLE relations (
    id VARCHAR(512) PRIMARY KEY,
    relation_type VARCHAR(512) NOT NULL,
    source_event_id VARCHAR(512) NOT NULL,
    created_at VARCHAR(24) DEFAULT (CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR), ' ', 'T'), 'Z')) NOT NULL,
    weight DOUBLE DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight <= 1.7976931348623157e308),
    schema_version BIGINT DEFAULT 1 NOT NULL CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE relation_participants (
    relation_id VARCHAR(512) NOT NULL,
    position BIGINT NOT NULL CHECK (position > 0),
    role VARCHAR(512) NOT NULL,
    target_type VARCHAR(24) NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id VARCHAR(512) NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE KEY relation_participant_identity ((CAST(UNHEX(SHA2(JSON_ARRAY(relation_id,target_type,target_id),256)) AS BINARY(32)))),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX relation_participants_target_idx ON relation_participants (target_type,
    target_id)
/
CREATE TRIGGER relation_participant_brane_ins BEFORE INSERT ON relation_participants FOR EACH ROW
BEGIN
DECLARE present BIGINT;

    IF NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = NEW.target_id;
        IF present != 1 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20003,MESSAGE_TEXT='Brane participant target is unavailable';
        END IF;
    END IF;
END
/
CREATE TRIGGER relation_participant_brane_upd BEFORE UPDATE ON relation_participants FOR EACH ROW
BEGIN
DECLARE present BIGINT;

    IF NEW.target_type = 'brane' THEN
        SELECT COUNT(*) INTO present FROM branes WHERE id = NEW.target_id;
        IF present != 1 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20003,MESSAGE_TEXT='Brane participant target is unavailable';
        END IF;
    END IF;
END
/
