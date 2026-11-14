-- Event-derived open-work locators; selected work retains canonical owner validation.
CREATE TABLE conversation_turn_heads (
    record_key VARCHAR(128) COLLATE utf8mb4_0900_bin PRIMARY KEY,
    conversation_id VARCHAR(128) COLLATE utf8mb4_0900_bin,
    latest_event_id VARCHAR(512) COLLATE utf8mb4_0900_bin NOT NULL,
    event_sequence BIGINT NOT NULL,
    state VARCHAR(128) COLLATE utf8mb4_0900_bin,
    event_count BIGINT NOT NULL,
    invalid INT NOT NULL CHECK(invalid IN (0,1)),
    candidate INT NOT NULL CHECK(candidate IN (0,1)),
    FOREIGN KEY(latest_event_id) REFERENCES events(id)
)
/
CREATE INDEX turn_heads_candidates ON conversation_turn_heads(candidate,record_key)
/
INSERT INTO conversation_turn_heads
WITH facts AS (SELECT COALESCE(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(e.payload_json,'turn_id')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin) END,'#') AS record_key,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(e.payload_json,'conversation_id')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin) END AS conversation_id,
    e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTR(e.event_type,26,128) AS state,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(e.payload_json,'turn_id')=1 AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(e.payload_json,'conversation_id')=1 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.schema_version')) COLLATE utf8mb4_0900_bin)='INTEGER' AND (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('1','2','3') AND intake_json_key_count(e.payload_json,'schema_version')=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.previous_revision')) COLLATE utf8mb4_0900_bin)='INTEGER' AND intake_json_key_count(e.payload_json,'previous_revision')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.previous_revision')) COLLATE utf8mb4_0900_bin) END AS previous_revision FROM events e WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')),
ordered AS (
    SELECT f.*,ROW_NUMBER() OVER(PARTITION BY record_key ORDER BY event_sequence) AS ordinal,
        LAG(state) OVER(PARTITION BY record_key ORDER BY event_sequence) AS previous_state,
        FIRST_VALUE(conversation_id) OVER(PARTITION BY record_key ORDER BY event_sequence) AS origin
    FROM facts f
), checked AS (
    SELECT o.*,CASE WHEN invalid=1 OR conversation_id<>origin OR conversation_id IS NULL
        OR (ordinal=1 AND state<>'accepted')
        OR (ordinal>1 AND (previous_revision IS NULL OR previous_revision<>CAST(ordinal-1 AS CHAR)
            OR NOT ((previous_state='accepted' AND state IN ('dispatch_started','cancelled')) OR (previous_state='dispatch_started' AND state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='agent_run_bound' AND state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='cancellation_requested' AND state IN ('cancelled','failed','outcome_unknown')))))
        OR ordinal>8 THEN 1 ELSE 0 END AS bad
    FROM ordered o
), summary AS (
    SELECT record_key,MAX(event_sequence) AS latest,COUNT(*) AS event_count,MAX(bad) AS invalid
    FROM checked GROUP BY record_key
)
SELECT c.record_key,c.conversation_id,c.latest_event_id,c.event_sequence,c.state,s.event_count,s.invalid,
    CASE WHEN s.invalid=1 OR c.state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END
FROM checked c JOIN summary s ON c.record_key=s.record_key AND c.event_sequence=s.latest
/
CREATE TRIGGER turn_head_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    DECLARE v_key VARCHAR(128); DECLARE v_conversation VARCHAR(128); DECLARE v_id VARCHAR(512);
    DECLARE v_sequence BIGINT; DECLARE v_state VARCHAR(128); DECLARE v_invalid INT;
    DECLARE v_previous LONGTEXT;
    IF NEW.event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') THEN
        SELECT n.record_key,n.conversation_id,n.latest_event_id,n.event_sequence,n.state,n.invalid,n.previous_revision
        INTO v_key,v_conversation,v_id,v_sequence,v_state,v_invalid,v_previous
        FROM (SELECT COALESCE(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(NEW.payload_json,'turn_id')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin) END,'#') AS record_key,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(NEW.payload_json,'conversation_id')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin) END AS conversation_id,
    NEW.id AS latest_event_id,NEW.sequence AS event_sequence,SUBSTR(NEW.event_type,26,128) AS state,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.turn_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(NEW.payload_json,'turn_id')=1 AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CHAR_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.conversation_id')) COLLATE utf8mb4_0900_bin))=36 AND intake_json_key_count(NEW.payload_json,'conversation_id')=1 AND NEW.source='kernel.conversation.runtime' AND NEW.actor_id IS NOT NULL AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.schema_version')) COLLATE utf8mb4_0900_bin)='INTEGER' AND (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.schema_version')) COLLATE utf8mb4_0900_bin) IN ('1','2','3') AND intake_json_key_count(NEW.payload_json,'schema_version')=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.previous_revision')) COLLATE utf8mb4_0900_bin)='INTEGER' AND intake_json_key_count(NEW.payload_json,'previous_revision')=1 THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.previous_revision')) COLLATE utf8mb4_0900_bin) END AS previous_revision) n;
        INSERT INTO conversation_turn_heads VALUES(v_key,v_conversation,v_id,v_sequence,v_state,1,
            CASE WHEN v_state='accepted' THEN v_invalid ELSE 1 END,1)
        ON DUPLICATE KEY UPDATE
            candidate=CASE WHEN conversation_turn_heads.invalid=1 OR v_invalid=1 OR NOT(v_conversation<=>conversation_turn_heads.conversation_id) OR v_previous IS NULL OR v_previous<>CAST(conversation_turn_heads.event_count AS CHAR) OR conversation_turn_heads.event_count>=8 OR NOT ((conversation_turn_heads.state='accepted' AND v_state IN ('dispatch_started','cancelled')) OR (conversation_turn_heads.state='dispatch_started' AND v_state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='agent_run_bound' AND v_state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='cancellation_requested' AND v_state IN ('cancelled','failed','outcome_unknown'))) OR v_state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END,
            invalid=CASE WHEN conversation_turn_heads.invalid=1 OR v_invalid=1 OR NOT(v_conversation<=>conversation_turn_heads.conversation_id) OR v_previous IS NULL OR v_previous<>CAST(conversation_turn_heads.event_count AS CHAR) OR conversation_turn_heads.event_count>=8 OR NOT ((conversation_turn_heads.state='accepted' AND v_state IN ('dispatch_started','cancelled')) OR (conversation_turn_heads.state='dispatch_started' AND v_state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='agent_run_bound' AND v_state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='cancellation_requested' AND v_state IN ('cancelled','failed','outcome_unknown'))) THEN 1 ELSE 0 END,
            latest_event_id=v_id,event_sequence=v_sequence,state=v_state,event_count=event_count+1;
    END IF;
END
/
CREATE TRIGGER mysql_changed_3d31e34184dff32b BEFORE INSERT ON conversation_turn_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0046c43f8427c382 BEFORE UPDATE ON conversation_turn_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_eb036838554eda70 BEFORE DELETE ON conversation_turn_heads FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
