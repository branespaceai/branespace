-- Current routing Profile coordinates; canonical events remain authoritative.
-- Explicit maintenance validates history and completes this derived projection.
ALTER TABLE events ADD routing_profile_id VARCHAR(39) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN source='kernel.profile.routing_presets' AND (JSON_TYPE(JSON_EXTRACT(payload_json, '$.profile_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.profile_id')) COLLATE utf8mb4_0900_bin))<=39 THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.profile_id')) COLLATE utf8mb4_0900_bin) END) VIRTUAL
/
CREATE INDEX routing_profile_events_idx ON events (routing_profile_id,sequence)
/
CREATE TABLE routing_profile_heads (
    profile_id VARCHAR(39) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(profile_id)<=39),
    status VARCHAR(7) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(status)<=7),
    creation_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(creation_event_id)<=36),
    current_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL CHECK (CHAR_LENGTH(current_event_id)<=36),
    PRIMARY KEY (profile_id),
    UNIQUE (creation_event_id),
    UNIQUE (current_event_id),
    FOREIGN KEY (creation_event_id) REFERENCES events(id),
    FOREIGN KEY (current_event_id) REFERENCES events(id),
    CHECK (status IN ('active','deleted'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX routing_profile_heads_page_idx ON routing_profile_heads (status,profile_id)
/
CREATE INDEX routing_profiles_page_idx ON routing_profiles (status,profile_id)
/
CREATE TABLE routing_profile_projection_state (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO routing_profile_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE routing_profile_global (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin CHECK (CHAR_LENGTH(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO routing_profile_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER mysql_changed_aee563af19e8b88e BEFORE INSERT ON routing_profile_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_dcc3da5b4823677d BEFORE UPDATE ON routing_profile_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_ebf43addd0ee8a21 BEFORE DELETE ON routing_profile_global FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c1fdb08bfe4ba8f7 BEFORE INSERT ON routing_profile_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_663816e289e952ce BEFORE UPDATE ON routing_profile_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_39ffb57b158042f9 BEFORE DELETE ON routing_profile_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_2b57ba70fc679d36 BEFORE INSERT ON routing_profile_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_4aa19c79af5ee271 BEFORE UPDATE ON routing_profile_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6251307cf90707a6 BEFORE DELETE ON routing_profile_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
