-- Event-derived open-work locator only; work admission still validates canonical facts.
CREATE TABLE conversation_turn_heads (
    record_key VARCHAR2(128) PRIMARY KEY,
    conversation_id VARCHAR2(128),
    latest_event_id VARCHAR2(128) NOT NULL REFERENCES events(id),
    event_sequence NUMBER(19) NOT NULL,
    state VARCHAR2(128),
    event_count NUMBER(19) NOT NULL,
    invalid NUMBER(19) NOT NULL CHECK(invalid IN (0,1)),
    candidate NUMBER(19) NOT NULL CHECK(candidate IN (0,1))
)
/
CREATE INDEX turn_heads_candidates ON conversation_turn_heads(candidate,record_key)
/
INSERT INTO conversation_turn_heads
WITH facts AS (SELECT COALESCE(CASE WHEN JSON_EXISTS(e.payload_json, '$?(@.turn_id.type() == "string")') AND length(JSON_VALUE(e.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 THEN JSON_VALUE(e.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR) END,'#') AS record_key,JSON_VALUE(e.payload_json,'$.conversation_id' RETURNING VARCHAR2(128) NULL ON ERROR) AS conversation_id,e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTR(e.event_type,26) AS state,CASE WHEN JSON_EXISTS(e.payload_json, '$?(@.turn_id.type() == "string")') AND length(JSON_VALUE(e.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 AND JSON_EXISTS(e.payload_json, '$?(@.conversation_id.type() == "string")') AND length(JSON_VALUE(e.payload_json,'$.conversation_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND JSON_EXISTS(e.payload_json, '$?(@.schema_version.type() == "number")') AND JSON_VALUE(e.payload_json,'$.schema_version' RETURNING NUMBER NULL ON ERROR) IN (1,2,3) THEN 0 ELSE 1 END AS invalid,JSON_VALUE(e.payload_json,'$.previous_revision' RETURNING NUMBER NULL ON ERROR) AS previous_revision FROM events e WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')),
ordered AS (
    SELECT f.*,ROW_NUMBER() OVER(PARTITION BY record_key ORDER BY event_sequence) AS ordinal,
        LAG(state) OVER(PARTITION BY record_key ORDER BY event_sequence) AS previous_state,
        FIRST_VALUE(conversation_id) OVER(PARTITION BY record_key ORDER BY event_sequence) AS origin
    FROM facts f
), checked AS (
    SELECT o.*,CASE WHEN invalid=1 OR conversation_id<>origin OR conversation_id IS NULL
        OR (ordinal=1 AND state<>'accepted')
        OR (ordinal>1 AND (previous_revision IS NULL OR previous_revision<>ordinal-1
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
DECLARE
    selected_key VARCHAR2(128); selected_conversation VARCHAR2(128); selected_id VARCHAR2(128);
    selected_sequence NUMBER; selected_state VARCHAR2(128); selected_invalid NUMBER;
    selected_previous NUMBER; previous_head conversation_turn_heads%ROWTYPE;
BEGIN
    IF :NEW.event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') THEN
        SELECT COALESCE(CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.turn_id.type() == "string")') AND length(JSON_VALUE(:NEW.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 THEN JSON_VALUE(:NEW.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR) END,'#') AS record_key,JSON_VALUE(:NEW.payload_json,'$.conversation_id' RETURNING VARCHAR2(128) NULL ON ERROR) AS conversation_id,:NEW.id AS latest_event_id,:NEW.sequence AS event_sequence,SUBSTR(:NEW.event_type,26) AS state,CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.turn_id.type() == "string")') AND length(JSON_VALUE(:NEW.payload_json,'$.turn_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 AND JSON_EXISTS(:NEW.payload_json, '$?(@.conversation_id.type() == "string")') AND length(JSON_VALUE(:NEW.payload_json,'$.conversation_id' RETURNING VARCHAR2(128) NULL ON ERROR))=36 AND :NEW.source='kernel.conversation.runtime' AND :NEW.actor_id IS NOT NULL AND JSON_EXISTS(:NEW.payload_json, '$?(@.schema_version.type() == "number")') AND JSON_VALUE(:NEW.payload_json,'$.schema_version' RETURNING NUMBER NULL ON ERROR) IN (1,2,3) THEN 0 ELSE 1 END AS invalid,JSON_VALUE(:NEW.payload_json,'$.previous_revision' RETURNING NUMBER NULL ON ERROR) AS previous_revision INTO selected_key,selected_conversation,selected_id,
            selected_sequence,selected_state,selected_invalid,selected_previous FROM dual;
        BEGIN
            SELECT * INTO previous_head FROM conversation_turn_heads WHERE record_key=selected_key FOR UPDATE;
            IF previous_head.invalid=1 OR selected_invalid=1 OR selected_conversation IS NULL
                OR selected_conversation<>previous_head.conversation_id OR selected_previous IS NULL
                OR selected_previous<>previous_head.event_count OR previous_head.event_count>=8
                OR NOT ((previous_head.state='accepted' AND selected_state IN ('dispatch_started','cancelled')) OR (previous_head.state='dispatch_started' AND selected_state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_head.state='agent_run_bound' AND selected_state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_head.state='cancellation_requested' AND selected_state IN ('cancelled','failed','outcome_unknown'))) THEN
                selected_invalid:=1;
            END IF;
            UPDATE conversation_turn_heads SET latest_event_id=selected_id,event_sequence=selected_sequence,
                state=selected_state,event_count=event_count+1,invalid=selected_invalid,
                candidate=CASE WHEN selected_invalid=1 OR selected_state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END
            WHERE record_key=selected_key;
        EXCEPTION WHEN NO_DATA_FOUND THEN
            INSERT INTO conversation_turn_heads VALUES(selected_key,selected_conversation,selected_id,
                selected_sequence,selected_state,1,
                CASE WHEN selected_state='accepted' THEN selected_invalid ELSE 1 END,1);
        END;
    END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_8E32B9AA23BD BEFORE INSERT OR UPDATE OR DELETE ON conversation_turn_heads BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
