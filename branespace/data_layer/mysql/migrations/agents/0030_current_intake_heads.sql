-- Event-derived intake locators. Selected candidates retain full owner validation.
CREATE TABLE conversation_intake_heads (
    kind VARCHAR(10) NOT NULL CHECK(kind IN ('routing','pending','occurrence')),
    coordinate_key BINARY(32) NOT NULL,
    record_key LONGTEXT NOT NULL,
    record_id VARCHAR(36),
    first_event_id VARCHAR(512) NOT NULL,
    first_sequence BIGINT NOT NULL,
    origin_session_id VARCHAR(36),
    session_id VARCHAR(36),
    latest_event_id VARCHAR(512) NOT NULL,
    event_sequence BIGINT NOT NULL,
    state LONGTEXT,
    invalid TINYINT NOT NULL CHECK(invalid IN (0,1)),
    candidate TINYINT NOT NULL CHECK(candidate IN (0,1)),
    PRIMARY KEY(kind,coordinate_key),
    FOREIGN KEY(first_event_id) REFERENCES events(id),
    FOREIGN KEY(latest_event_id) REFERENCES events(id),
    INDEX intake_current_session(kind,candidate,session_id,first_sequence,coordinate_key),
    INDEX intake_current_origin(kind,candidate,origin_session_id,first_sequence,coordinate_key),
    INDEX intake_current_identity(kind,record_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- Native JSON extraction normalizes duplicate names. Count only raw top-level
-- member names, decoding escapes through JSON_UNQUOTE after lexical isolation.
CREATE FUNCTION intake_json_key_count(document LONGTEXT CHARACTER SET utf8mb4,
    member_name VARCHAR(64) CHARACTER SET utf8mb4) RETURNS INT
DETERMINISTIC NO SQL SQL SECURITY DEFINER
BEGIN
    DECLARE position_value INT DEFAULT 1;
    DECLARE length_value INT;
    DECLARE depth_value INT DEFAULT 0;
    DECLARE token_start INT DEFAULT 0;
    DECLARE quoted_value BOOLEAN DEFAULT FALSE;
    DECLARE escaped_value BOOLEAN DEFAULT FALSE;
    DECLARE next_position INT;
    DECLARE total_value INT DEFAULT 0;
    DECLARE character_value CHAR(1) CHARACTER SET utf8mb4;
    SET length_value=CHAR_LENGTH(document);
    WHILE position_value<=length_value DO
        SET character_value=SUBSTRING(document,position_value,1);
        IF quoted_value THEN
            IF escaped_value THEN SET escaped_value=FALSE;
            ELSEIF character_value=CHAR(92) THEN SET escaped_value=TRUE;
            ELSEIF character_value=CHAR(34) THEN
                SET quoted_value=FALSE;
                IF depth_value=1 THEN
                    SET next_position=position_value+1;
                    WHILE next_position<=length_value AND
                        LOCATE(SUBSTRING(document,next_position,1),CONCAT(' ',CHAR(9),CHAR(10),CHAR(13)))>0 DO
                        SET next_position=next_position+1;
                    END WHILE;
                    IF SUBSTRING(document,next_position,1)=':' AND
                        BINARY JSON_UNQUOTE(SUBSTRING(document,token_start,position_value-token_start+1))=BINARY member_name THEN
                        SET total_value=total_value+1;
                    END IF;
                END IF;
            END IF;
        ELSEIF character_value=CHAR(34) THEN
            SET quoted_value=TRUE;
            SET token_start=position_value;
        ELSEIF character_value IN ('{','[') THEN SET depth_value=depth_value+1;
        ELSEIF character_value IN ('}',']') THEN SET depth_value=depth_value-1;
        END IF;
        SET position_value=position_value+1;
    END WHILE;
    RETURN total_value;
END
/
CREATE INDEX events_intake_routing_identity ON events(event_type,(CASE WHEN event_type='kernel.profile_routing.attempt.updated' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.attempt_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END),sequence)
/
ALTER TABLE conversation_routing_attempts ADD COLUMN intake_candidate TINYINT GENERATED ALWAYS AS (state NOT IN ('submitted','failed','outcome_unknown','cancelled')) VIRTUAL INVISIBLE
/
CREATE INDEX intake_routing_projection ON conversation_routing_attempts(conversation_id,intake_candidate,attempt_id)
/
INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.id,e.sequence,e.actor_id,UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.attempt_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) AS coordinate_key,
        CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.attempt_id') AS CHAR CHARACTER SET utf8mb4),'null')) AS record_key,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin) END AS record_id,
        CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END AS session_id,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END AS state,((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR NOT(e.source<=>'kernel.profile_routing') OR NOT(e.actor_id<=>'local.node.operator') OR intake_json_key_count(e.payload_json,'attempt_id')<>1 OR intake_json_key_count(e.payload_json,'session_id')<>1 OR intake_json_key_count(e.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING') AS invalid
    FROM events e WHERE e.event_type='kernel.profile_routing.attempt.updated'
), summary AS (
    SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY coordinate_key
), selected AS (
    SELECT s.*,f.id AS first_event_id,l.id AS latest_event_id,l.record_id,l.session_id,l.state,
        o.session_id AS origin_session_id,
        CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND BINARY x.record_key<>BINARY f.record_key) THEN NULL ELSE f.record_key END AS record_key,
        (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS(
            SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND x.sequence>=s.origin_sequence AND NOT(x.session_id<=>o.session_id)))) AS invalid_value
    FROM summary s JOIN facts f ON f.sequence=s.first_sequence
    JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
SELECT 'routing',coordinate_key,record_key,record_id,first_event_id,first_sequence,
    origin_session_id,session_id,latest_event_id,event_sequence,state,invalid_value,
    (invalid_value OR COALESCE(state NOT IN ('submitted','failed','outcome_unknown','cancelled'),1)) FROM selected
/
CREATE TRIGGER intake_routing_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    DECLARE selected_key BINARY(32);
    DECLARE exact_key LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_session VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_state LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE invalid_value TINYINT;
    IF NEW.event_type='kernel.profile_routing.attempt.updated' THEN
        SET exact_key=CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(NEW.payload_json,'$.attempt_id') AS CHAR CHARACTER SET utf8mb4),'null'));
        SET selected_key=UNHEX(SHA2(exact_key,256));
        SET selected_id=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_session=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_state=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END;
        SET invalid_value=((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR NOT(NEW.source<=>'kernel.profile_routing') OR NOT(NEW.actor_id<=>'local.node.operator') OR intake_json_key_count(NEW.payload_json,'attempt_id')<>1 OR intake_json_key_count(NEW.payload_json,'session_id')<>1 OR intake_json_key_count(NEW.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING');
        IF EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='routing'
            AND coordinate_key=selected_key AND BINARY record_key<>BINARY exact_key) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake coordinate differs';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='routing' AND coordinate_key=selected_key)
            AND EXISTS(SELECT 1 FROM events WHERE event_type='kernel.profile_routing.attempt.updated'
                AND (CASE WHEN event_type='kernel.profile_routing.attempt.updated' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.attempt_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.attempt_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END)=selected_key AND sequence<NEW.sequence) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake locators are unavailable';
        END IF;
        INSERT INTO conversation_intake_heads VALUES (
            'routing',selected_key,exact_key,selected_id,NEW.id,NEW.sequence,selected_session,
            selected_session,NEW.id,NEW.sequence,selected_state,invalid_value,
            (invalid_value OR COALESCE(selected_state NOT IN ('submitted','failed','outcome_unknown','cancelled'),1)))
        ON DUPLICATE KEY UPDATE
            invalid=IF(NEW.sequence>event_sequence,invalid OR invalid_value
                OR NOT(NEW.actor_id<=>(SELECT actor_id FROM events WHERE id=first_event_id))
                OR (origin_session_id IS NOT NULL AND NOT(selected_session<=>origin_session_id)),invalid),
            candidate=IF(NEW.sequence>event_sequence,invalid OR COALESCE(selected_state NOT IN ('submitted','failed','outcome_unknown','cancelled'),1),candidate),
            record_id=IF(NEW.sequence>event_sequence,selected_id,record_id),
            origin_session_id=IF(NEW.sequence>event_sequence,COALESCE(origin_session_id,selected_session),origin_session_id),
            session_id=IF(NEW.sequence>event_sequence,selected_session,session_id),
            latest_event_id=IF(NEW.sequence>event_sequence,NEW.id,latest_event_id),
            state=IF(NEW.sequence>event_sequence,selected_state,state),
            event_sequence=GREATEST(event_sequence,NEW.sequence);
    END IF;
END
/
CREATE INDEX events_intake_pending_identity ON events(event_type,(CASE WHEN event_type='kernel.conversation_inputs.updated' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.input_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END),sequence)
/
ALTER TABLE conversation_pending_inputs ADD COLUMN intake_candidate TINYINT GENERATED ALWAYS AS (state NOT IN ('completed','removed')) VIRTUAL INVISIBLE
/
CREATE INDEX intake_pending_projection ON conversation_pending_inputs(session_id,intake_candidate,input_id)
/
INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.id,e.sequence,e.actor_id,UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.input_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) AS coordinate_key,
        CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.input_id') AS CHAR CHARACTER SET utf8mb4),'null')) AS record_key,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin) END AS record_id,
        CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END AS session_id,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END AS state,((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR NOT(e.source<=>'kernel.conversation_inputs') OR (e.actor_id IS NULL OR CHAR_LENGTH(e.actor_id)=0) OR intake_json_key_count(e.payload_json,'input_id')<>1 OR intake_json_key_count(e.payload_json,'session_id')<>1 OR intake_json_key_count(e.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING') AS invalid
    FROM events e WHERE e.event_type='kernel.conversation_inputs.updated'
), summary AS (
    SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY coordinate_key
), selected AS (
    SELECT s.*,f.id AS first_event_id,l.id AS latest_event_id,l.record_id,l.session_id,l.state,
        o.session_id AS origin_session_id,
        CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND BINARY x.record_key<>BINARY f.record_key) THEN NULL ELSE f.record_key END AS record_key,
        (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS(
            SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND x.sequence>=s.origin_sequence AND NOT(x.session_id<=>o.session_id)))) AS invalid_value
    FROM summary s JOIN facts f ON f.sequence=s.first_sequence
    JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
SELECT 'pending',coordinate_key,record_key,record_id,first_event_id,first_sequence,
    origin_session_id,session_id,latest_event_id,event_sequence,state,invalid_value,
    (invalid_value OR COALESCE(state NOT IN ('completed','removed'),1)) FROM selected
/
CREATE TRIGGER intake_pending_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    DECLARE selected_key BINARY(32);
    DECLARE exact_key LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_session VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_state LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE invalid_value TINYINT;
    IF NEW.event_type='kernel.conversation_inputs.updated' THEN
        SET exact_key=CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(NEW.payload_json,'$.input_id') AS CHAR CHARACTER SET utf8mb4),'null'));
        SET selected_key=UNHEX(SHA2(exact_key,256));
        SET selected_id=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_session=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_state=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END;
        SET invalid_value=((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR NOT(NEW.source<=>'kernel.conversation_inputs') OR (NEW.actor_id IS NULL OR CHAR_LENGTH(NEW.actor_id)=0) OR intake_json_key_count(NEW.payload_json,'input_id')<>1 OR intake_json_key_count(NEW.payload_json,'session_id')<>1 OR intake_json_key_count(NEW.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING');
        IF EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='pending'
            AND coordinate_key=selected_key AND BINARY record_key<>BINARY exact_key) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake coordinate differs';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='pending' AND coordinate_key=selected_key)
            AND EXISTS(SELECT 1 FROM events WHERE event_type='kernel.conversation_inputs.updated'
                AND (CASE WHEN event_type='kernel.conversation_inputs.updated' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.input_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.input_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END)=selected_key AND sequence<NEW.sequence) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake locators are unavailable';
        END IF;
        INSERT INTO conversation_intake_heads VALUES (
            'pending',selected_key,exact_key,selected_id,NEW.id,NEW.sequence,selected_session,
            selected_session,NEW.id,NEW.sequence,selected_state,invalid_value,
            (invalid_value OR COALESCE(selected_state NOT IN ('completed','removed'),1)))
        ON DUPLICATE KEY UPDATE
            invalid=IF(NEW.sequence>event_sequence,invalid OR invalid_value
                OR NOT(NEW.actor_id<=>(SELECT actor_id FROM events WHERE id=first_event_id))
                OR (origin_session_id IS NOT NULL AND NOT(selected_session<=>origin_session_id)),invalid),
            candidate=IF(NEW.sequence>event_sequence,invalid OR COALESCE(selected_state NOT IN ('completed','removed'),1),candidate),
            record_id=IF(NEW.sequence>event_sequence,selected_id,record_id),
            origin_session_id=IF(NEW.sequence>event_sequence,COALESCE(origin_session_id,selected_session),origin_session_id),
            session_id=IF(NEW.sequence>event_sequence,selected_session,session_id),
            latest_event_id=IF(NEW.sequence>event_sequence,NEW.id,latest_event_id),
            state=IF(NEW.sequence>event_sequence,selected_state,state),
            event_sequence=GREATEST(event_sequence,NEW.sequence);
    END IF;
END
/
CREATE INDEX events_intake_occurrence_identity ON events(event_type,(CASE WHEN event_type='kernel.scheduling.occurrence' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.occurrence_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END),sequence)
/
ALTER TABLE scheduled_occurrences ADD COLUMN intake_candidate TINYINT GENERATED ALWAYS AS (state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped')) VIRTUAL INVISIBLE
/
CREATE INDEX intake_occurrence_projection ON scheduled_occurrences(session_id,intake_candidate,occurrence_id)
/
INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.id,e.sequence,e.actor_id,UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.occurrence_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) AS coordinate_key,
        CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(e.payload_json,'$.occurrence_id') AS CHAR CHARACTER SET utf8mb4),'null')) AS record_key,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin) END AS record_id,
        CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END AS session_id,CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END AS state,((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin),'missing')<>'NULL' AND ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL)) OR NOT(e.source<=>'kernel.scheduling') OR NOT(e.actor_id<=>'local.node.operator') OR intake_json_key_count(e.payload_json,'occurrence_id')<>1 OR intake_json_key_count(e.payload_json,'session_id')<>1 OR intake_json_key_count(e.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING') AS invalid
    FROM events e WHERE e.event_type='kernel.scheduling.occurrence'
), summary AS (
    SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY coordinate_key
), selected AS (
    SELECT s.*,f.id AS first_event_id,l.id AS latest_event_id,l.record_id,l.session_id,l.state,
        o.session_id AS origin_session_id,
        CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND BINARY x.record_key<>BINARY f.record_key) THEN NULL ELSE f.record_key END AS record_key,
        (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS(
            SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
            AND x.sequence>=s.origin_sequence AND NOT(x.session_id<=>o.session_id)))) AS invalid_value
    FROM summary s JOIN facts f ON f.sequence=s.first_sequence
    JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
SELECT 'occurrence',coordinate_key,record_key,record_id,first_event_id,first_sequence,
    origin_session_id,session_id,latest_event_id,event_sequence,state,invalid_value,
    (invalid_value OR COALESCE(state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1)) FROM selected
/
CREATE TRIGGER intake_occurrence_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    DECLARE selected_key BINARY(32);
    DECLARE exact_key LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_session VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE selected_state LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
    DECLARE invalid_value TINYINT;
    IF NEW.event_type='kernel.scheduling.occurrence' THEN
        SET exact_key=CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id') AS CHAR CHARACTER SET utf8mb4),'null'));
        SET selected_key=UNHEX(SHA2(exact_key,256));
        SET selected_id=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_session=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END;
        SET selected_state=CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin) END;
        SET invalid_value=((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin) END) IS NULL OR (COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin),'missing')<>'NULL' AND ((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin))=36 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.session_id')) COLLATE utf8mb4_0900_bin) END) IS NULL)) OR NOT(NEW.source<=>'kernel.scheduling') OR NOT(NEW.actor_id<=>'local.node.operator') OR intake_json_key_count(NEW.payload_json,'occurrence_id')<>1 OR intake_json_key_count(NEW.payload_json,'session_id')<>1 OR intake_json_key_count(NEW.payload_json,'state')<>1 OR COALESCE((JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.state')) COLLATE utf8mb4_0900_bin),'missing')<>'STRING');
        IF EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='occurrence'
            AND coordinate_key=selected_key AND BINARY record_key<>BINARY exact_key) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake coordinate differs';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM conversation_intake_heads WHERE kind='occurrence' AND coordinate_key=selected_key)
            AND EXISTS(SELECT 1 FROM events WHERE event_type='kernel.scheduling.occurrence'
                AND (CASE WHEN event_type='kernel.scheduling.occurrence' AND JSON_VALID(payload_json) THEN UNHEX(SHA2(CONCAT(COALESCE((JSON_TYPE(JSON_EXTRACT(payload_json,'$.occurrence_id')) COLLATE utf8mb4_0900_bin),'missing'),':',COALESCE(CAST(JSON_EXTRACT(payload_json,'$.occurrence_id') AS CHAR CHARACTER SET utf8mb4),'null')),256)) END)=selected_key AND sequence<NEW.sequence) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20030,MESSAGE_TEXT='Current intake locators are unavailable';
        END IF;
        INSERT INTO conversation_intake_heads VALUES (
            'occurrence',selected_key,exact_key,selected_id,NEW.id,NEW.sequence,selected_session,
            selected_session,NEW.id,NEW.sequence,selected_state,invalid_value,
            (invalid_value OR COALESCE(selected_state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1)))
        ON DUPLICATE KEY UPDATE
            invalid=IF(NEW.sequence>event_sequence,invalid OR invalid_value
                OR NOT(NEW.actor_id<=>(SELECT actor_id FROM events WHERE id=first_event_id))
                OR (origin_session_id IS NOT NULL AND NOT(selected_session<=>origin_session_id)),invalid),
            candidate=IF(NEW.sequence>event_sequence,invalid OR COALESCE(selected_state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1),candidate),
            record_id=IF(NEW.sequence>event_sequence,selected_id,record_id),
            origin_session_id=IF(NEW.sequence>event_sequence,COALESCE(origin_session_id,selected_session),origin_session_id),
            session_id=IF(NEW.sequence>event_sequence,selected_session,session_id),
            latest_event_id=IF(NEW.sequence>event_sequence,NEW.id,latest_event_id),
            state=IF(NEW.sequence>event_sequence,selected_state,state),
            event_sequence=GREATEST(event_sequence,NEW.sequence);
    END IF;
END
/
CREATE TRIGGER mysql_changed_ac616e5c8934d2f1 BEFORE INSERT ON conversation_intake_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_88d79f1381b823e7 BEFORE UPDATE ON conversation_intake_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_f39b9e3a27908934 BEFORE DELETE ON conversation_intake_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/

-- First-submission source candidates; full typed equality remains in the reader.
ALTER TABLE events ADD COLUMN accepted_conversation_prefix VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (
    CASE WHEN event_type='kernel.conversation.turn.accepted'
        AND (JSON_TYPE(JSON_EXTRACT(payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin='STRING'
    THEN LEFT((JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin),36) END
) STORED
/
ALTER TABLE events ADD COLUMN accepted_turn_prefix VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (
    CASE WHEN event_type='kernel.conversation.turn.accepted'
        AND (JSON_TYPE(JSON_EXTRACT(payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin='STRING'
    THEN LEFT((JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin),36) END
) STORED
/
CREATE INDEX events_accepted_conversation ON events(accepted_conversation_prefix,sequence)
/
CREATE INDEX events_accepted_turn ON events(accepted_turn_prefix,sequence)
/
