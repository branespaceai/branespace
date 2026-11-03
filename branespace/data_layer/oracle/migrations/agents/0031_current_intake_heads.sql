-- Protected structural locators; full selected receipts retain existing validation.
CREATE TABLE conversation_intake_heads (
    kind VARCHAR2(10 CHAR) NOT NULL CHECK(kind IN ('routing','pending','occurrence')),
    coordinate_key RAW(32) NOT NULL,
    record_key CLOB NOT NULL,
    record_id VARCHAR2(36 CHAR),
    first_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    first_sequence NUMBER(19) NOT NULL,
    first_actor VARCHAR2(512 CHAR),
    origin_session_id VARCHAR2(36 CHAR),
    session_id VARCHAR2(36 CHAR),
    latest_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    event_sequence NUMBER(19) NOT NULL,
    state VARCHAR2(64 CHAR),
    invalid NUMBER(1) NOT NULL CHECK(invalid IN (0,1)),
    candidate NUMBER(1) NOT NULL CHECK(candidate IN (0,1)),
    CONSTRAINT conversation_intake_heads_pk PRIMARY KEY(kind,coordinate_key)
)
/
CREATE INDEX intake_current_session ON conversation_intake_heads(kind,candidate,session_id,first_sequence,coordinate_key)
/
CREATE INDEX intake_current_origin ON conversation_intake_heads(kind,candidate,origin_session_id,first_sequence,coordinate_key)
/
CREATE INDEX intake_current_identity ON conversation_intake_heads(kind,record_id)
/
-- Full typed JSON value, without a scalar length limit. The wrapper distinguishes
-- missing, null, scalar strings, arrays and objects. The native hash is only an index;
-- every collision is checked against this complete key before any head mutation.
CREATE FUNCTION intake_record_key(p_payload CLOB,p_kind VARCHAR2)
RETURN CLOB AUTHID DEFINER DETERMINISTIC IS selected CLOB;
BEGIN
    SELECT CASE p_kind
        WHEN 'routing' THEN JSON_QUERY(p_payload,'$.attempt_id' RETURNING CLOB WITH WRAPPER)
        WHEN 'pending' THEN JSON_QUERY(p_payload,'$.input_id' RETURNING CLOB WITH WRAPPER)
        WHEN 'occurrence' THEN JSON_QUERY(p_payload,'$.occurrence_id' RETURNING CLOB WITH WRAPPER)
        ELSE NULL END INTO selected FROM dual;
    IF p_kind NOT IN ('routing','pending','occurrence') OR p_kind IS NULL THEN
        RAISE_APPLICATION_ERROR(-20031,'Current intake locators are unavailable');
    END IF;
    RETURN COALESCE(selected,TO_CLOB('[]'));
END;
/
CREATE INDEX events_intake_routing_identity ON events(CASE WHEN event_type='kernel.profile_routing.attempt.updated' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('routing'),intake_record_key(payload_json,'routing'),TO_CLOB('record'),TO_CLOB('v1')) END,sequence)
/
CREATE INDEX intake_routing_projection ON conversation_routing_attempts(CASE WHEN state NOT IN ('submitted','failed','outcome_unknown','cancelled') THEN conversation_id END,CASE WHEN state NOT IN ('submitted','failed','outcome_unknown','cancelled') THEN attempt_id END)
/
CREATE INDEX events_intake_pending_identity ON events(CASE WHEN event_type='kernel.conversation_inputs.updated' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('pending'),intake_record_key(payload_json,'pending'),TO_CLOB('record'),TO_CLOB('v1')) END,sequence)
/
CREATE INDEX intake_pending_projection ON conversation_pending_inputs(CASE WHEN state NOT IN ('completed','removed') THEN session_id END,CASE WHEN state NOT IN ('completed','removed') THEN input_id END)
/
CREATE INDEX events_intake_occurrence_identity ON events(CASE WHEN event_type='kernel.scheduling.occurrence' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('occurrence'),intake_record_key(payload_json,'occurrence'),TO_CLOB('record'),TO_CLOB('v1')) END,sequence)
/
CREATE INDEX intake_occurrence_projection ON scheduled_occurrences(CASE WHEN state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped') THEN session_id END,CASE WHEN state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped') THEN occurrence_id END)
/
-- Owner-only routine shared by forward backfill and canonical INSERT triggers.
-- No EVENTS query occurs here, so row triggers cannot read a mutating table.
CREATE PROCEDURE intake_head_event(
    p_kind VARCHAR2,p_id VARCHAR2,p_sequence NUMBER,p_actor VARCHAR2,p_source VARCHAR2,
    p_payload CLOB,p_created OUT NUMBER,p_coordinate OUT RAW
) AUTHID DEFINER IS
    selected_key CLOB; selected_record VARCHAR2(36); selected_session VARCHAR2(36);
    selected_state VARCHAR2(64); selected_invalid NUMBER; selected_candidate NUMBER;
    expected_source VARCHAR2(64); session_type VARCHAR2(16);
    previous conversation_intake_heads%ROWTYPE;
BEGIN
    p_created:=0;
    selected_key:=intake_record_key(p_payload,p_kind);
    p_coordinate:=scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB(p_kind),
        selected_key,TO_CLOB('record'),TO_CLOB('v1'));
    SELECT CASE p_kind
        WHEN 'routing' THEN CASE WHEN JSON_VALUE(p_payload,'$.attempt_id.type()')='string' THEN JSON_VALUE(p_payload,'$.attempt_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END
        WHEN 'pending' THEN CASE WHEN JSON_VALUE(p_payload,'$.input_id.type()')='string' THEN JSON_VALUE(p_payload,'$.input_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END
        WHEN 'occurrence' THEN CASE WHEN JSON_VALUE(p_payload,'$.occurrence_id.type()')='string' THEN JSON_VALUE(p_payload,'$.occurrence_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END
        END,
        CASE WHEN JSON_VALUE(p_payload,'$.session_id.type()')='string'
            THEN JSON_VALUE(p_payload,'$.session_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
        CASE WHEN JSON_VALUE(p_payload,'$.state.type()')='string'
            THEN JSON_VALUE(p_payload,'$.state.stringOnly()' RETURNING VARCHAR2(64) NULL ON ERROR) END,
        JSON_VALUE(p_payload,'$.session_id.type()'),
        CASE WHEN p_payload IS JSON STRICT WITH UNIQUE KEYS
            AND JSON_VALUE(p_payload,'$.type()')='object' THEN 0 ELSE 1 END,
        CASE p_kind
        WHEN 'routing' THEN 'kernel.profile_routing'
        WHEN 'pending' THEN 'kernel.conversation_inputs'
        WHEN 'occurrence' THEN 'kernel.scheduling'
        END
    INTO selected_record,selected_session,selected_state,session_type,selected_invalid,expected_source
    FROM dual;
    -- Oracle's raw uniqueness predicate conservatively marks every duplicate-bearing
    -- payload invalid. It never rejects the append or conceals an assignable scope.
    IF selected_record IS NULL OR LENGTH(selected_record)<>36 THEN
        selected_record:=NULL; selected_invalid:=1;
    END IF;
    IF selected_session IS NOT NULL AND LENGTH(selected_session)<>36 THEN selected_session:=NULL; END IF;
    IF (selected_session IS NULL AND NOT(p_kind='occurrence' AND session_type='null'))
        OR session_type IS NULL THEN selected_invalid:=1; END IF;
    IF selected_state IS NULL OR p_source<>expected_source OR p_source IS NULL
        OR p_actor IS NULL OR (p_kind<>'pending' AND p_actor<>'local.node.operator') THEN
        selected_invalid:=1;
    END IF;
    SELECT CASE p_kind
        WHEN 'routing' THEN CASE WHEN selected_state IN ('submitted','failed','outcome_unknown','cancelled') THEN 0 ELSE 1 END
        WHEN 'pending' THEN CASE WHEN selected_state IN ('completed','removed') THEN 0 ELSE 1 END
        WHEN 'occurrence' THEN CASE WHEN selected_state IN ('completed','failed','cancelled','outcome_unknown','skipped') THEN 0 ELSE 1 END
        END INTO selected_candidate FROM dual;
    LOOP
        BEGIN
            SELECT * INTO previous FROM conversation_intake_heads
            WHERE kind=p_kind AND coordinate_key=p_coordinate FOR UPDATE;
            EXIT;
        EXCEPTION WHEN NO_DATA_FOUND THEN
            BEGIN
                INSERT INTO conversation_intake_heads VALUES(
                    p_kind,p_coordinate,selected_key,selected_record,p_id,p_sequence,p_actor,
                    selected_session,selected_session,p_id,p_sequence,selected_state,
                    selected_invalid,GREATEST(selected_invalid,selected_candidate));
                p_created:=1; RETURN;
            EXCEPTION WHEN DUP_VAL_ON_INDEX THEN NULL;
            END;
        END;
    END LOOP;
    IF DBMS_LOB.COMPARE(previous.record_key,selected_key)<>0 THEN
        RAISE_APPLICATION_ERROR(-20031,'Current intake locators are unavailable');
    END IF;
    IF p_sequence>previous.event_sequence THEN
        IF previous.invalid=1 OR previous.first_actor<>p_actor
            OR (previous.first_actor IS NULL AND p_actor IS NOT NULL)
            OR (previous.first_actor IS NOT NULL AND p_actor IS NULL)
            OR (previous.origin_session_id IS NOT NULL
                AND (previous.origin_session_id<>selected_session OR selected_session IS NULL)) THEN
            selected_invalid:=1;
        END IF;
        UPDATE conversation_intake_heads SET record_id=selected_record,
            origin_session_id=COALESCE(previous.origin_session_id,selected_session),
            session_id=selected_session,latest_event_id=p_id,event_sequence=p_sequence,
            state=selected_state,invalid=selected_invalid,
            candidate=GREATEST(selected_invalid,selected_candidate)
        WHERE kind=p_kind AND coordinate_key=p_coordinate;
    END IF;
END;
/
DECLARE created NUMBER; coordinate RAW(32);
BEGIN
    FOR event IN (SELECT id,sequence,actor_id,source,payload_json,
        CASE event_type
            WHEN 'kernel.profile_routing.attempt.updated' THEN 'routing'
            WHEN 'kernel.conversation_inputs.updated' THEN 'pending'
            WHEN 'kernel.scheduling.occurrence' THEN 'occurrence'
        END AS kind FROM events WHERE event_type IN ('kernel.profile_routing.attempt.updated','kernel.conversation_inputs.updated','kernel.scheduling.occurrence') ORDER BY sequence) LOOP
        intake_head_event(event.kind,event.id,event.sequence,event.actor_id,event.source,
            event.payload_json,created,coordinate);
    END LOOP;
END;
/
CREATE TRIGGER intake_routing_event_insert
FOR INSERT ON events COMPOUND TRIGGER
    TYPE count_list IS TABLE OF PLS_INTEGER INDEX BY VARCHAR2(64);
    TYPE flag_list IS TABLE OF BOOLEAN INDEX BY VARCHAR2(64);
    incoming count_list; created flag_list;
    AFTER EACH ROW IS selected RAW(32); newly_created NUMBER; token VARCHAR2(64);
    BEGIN
        IF :NEW.event_type='kernel.profile_routing.attempt.updated' THEN
            intake_head_event('routing',:NEW.id,:NEW.sequence,:NEW.actor_id,:NEW.source,
                :NEW.payload_json,newly_created,selected);
            token:=RAWTOHEX(selected);
            IF NOT incoming.EXISTS(token) THEN incoming(token):=0; created(token):=FALSE; END IF;
            incoming(token):=incoming(token)+1;
            IF newly_created=1 THEN created(token):=TRUE; END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS token VARCHAR2(64); represented NUMBER; full_key CLOB;
    BEGIN
        token:=incoming.FIRST;
        WHILE token IS NOT NULL LOOP
            IF created(token) THEN
                SELECT record_key INTO full_key FROM conversation_intake_heads
                    WHERE kind='routing' AND coordinate_key=HEXTORAW(token);
                -- Include every inserted row for this exact key in this statement.
                -- Prior canonical history means a deleted head must not reset to a new one.
                SELECT COUNT(*) INTO represented FROM events
                WHERE (CASE WHEN event_type='kernel.profile_routing.attempt.updated' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('routing'),intake_record_key(payload_json,'routing'),TO_CLOB('record'),TO_CLOB('v1')) END)=HEXTORAW(token)
                    AND DBMS_LOB.COMPARE(intake_record_key(payload_json,'routing'),full_key)=0;
                IF represented<>incoming(token) THEN
                    RAISE_APPLICATION_ERROR(-20031,'Current intake locators are unavailable');
                END IF;
            END IF;
            token:=incoming.NEXT(token);
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER intake_pending_event_insert
FOR INSERT ON events COMPOUND TRIGGER
    TYPE count_list IS TABLE OF PLS_INTEGER INDEX BY VARCHAR2(64);
    TYPE flag_list IS TABLE OF BOOLEAN INDEX BY VARCHAR2(64);
    incoming count_list; created flag_list;
    AFTER EACH ROW IS selected RAW(32); newly_created NUMBER; token VARCHAR2(64);
    BEGIN
        IF :NEW.event_type='kernel.conversation_inputs.updated' THEN
            intake_head_event('pending',:NEW.id,:NEW.sequence,:NEW.actor_id,:NEW.source,
                :NEW.payload_json,newly_created,selected);
            token:=RAWTOHEX(selected);
            IF NOT incoming.EXISTS(token) THEN incoming(token):=0; created(token):=FALSE; END IF;
            incoming(token):=incoming(token)+1;
            IF newly_created=1 THEN created(token):=TRUE; END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS token VARCHAR2(64); represented NUMBER; full_key CLOB;
    BEGIN
        token:=incoming.FIRST;
        WHILE token IS NOT NULL LOOP
            IF created(token) THEN
                SELECT record_key INTO full_key FROM conversation_intake_heads
                    WHERE kind='pending' AND coordinate_key=HEXTORAW(token);
                -- Include every inserted row for this exact key in this statement.
                -- Prior canonical history means a deleted head must not reset to a new one.
                SELECT COUNT(*) INTO represented FROM events
                WHERE (CASE WHEN event_type='kernel.conversation_inputs.updated' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('pending'),intake_record_key(payload_json,'pending'),TO_CLOB('record'),TO_CLOB('v1')) END)=HEXTORAW(token)
                    AND DBMS_LOB.COMPARE(intake_record_key(payload_json,'pending'),full_key)=0;
                IF represented<>incoming(token) THEN
                    RAISE_APPLICATION_ERROR(-20031,'Current intake locators are unavailable');
                END IF;
            END IF;
            token:=incoming.NEXT(token);
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER intake_occurrence_event_insert
FOR INSERT ON events COMPOUND TRIGGER
    TYPE count_list IS TABLE OF PLS_INTEGER INDEX BY VARCHAR2(64);
    TYPE flag_list IS TABLE OF BOOLEAN INDEX BY VARCHAR2(64);
    incoming count_list; created flag_list;
    AFTER EACH ROW IS selected RAW(32); newly_created NUMBER; token VARCHAR2(64);
    BEGIN
        IF :NEW.event_type='kernel.scheduling.occurrence' THEN
            intake_head_event('occurrence',:NEW.id,:NEW.sequence,:NEW.actor_id,:NEW.source,
                :NEW.payload_json,newly_created,selected);
            token:=RAWTOHEX(selected);
            IF NOT incoming.EXISTS(token) THEN incoming(token):=0; created(token):=FALSE; END IF;
            incoming(token):=incoming(token)+1;
            IF newly_created=1 THEN created(token):=TRUE; END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS token VARCHAR2(64); represented NUMBER; full_key CLOB;
    BEGIN
        token:=incoming.FIRST;
        WHILE token IS NOT NULL LOOP
            IF created(token) THEN
                SELECT record_key INTO full_key FROM conversation_intake_heads
                    WHERE kind='occurrence' AND coordinate_key=HEXTORAW(token);
                -- Include every inserted row for this exact key in this statement.
                -- Prior canonical history means a deleted head must not reset to a new one.
                SELECT COUNT(*) INTO represented FROM events
                WHERE (CASE WHEN event_type='kernel.scheduling.occurrence' THEN scoped_fact_coordinate(TO_CLOB('intake/v1'),TO_CLOB('occurrence'),intake_record_key(payload_json,'occurrence'),TO_CLOB('record'),TO_CLOB('v1')) END)=HEXTORAW(token)
                    AND DBMS_LOB.COMPARE(intake_record_key(payload_json,'occurrence'),full_key)=0;
                IF represented<>incoming(token) THEN
                    RAISE_APPLICATION_ERROR(-20031,'Current intake locators are unavailable');
                END IF;
            END IF;
            token:=incoming.NEXT(token);
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER ORACLE_CHANGED_CF7F729264AF BEFORE INSERT OR UPDATE OR DELETE ON CONVERSATION_INTAKE_HEADS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
-- First-submission source candidates; full typed equality remains in the reader.
CREATE INDEX events_accepted_conversation ON events(
    CASE WHEN event_type='kernel.conversation.turn.accepted' THEN JSON_VALUE(payload_json,'$.conversation_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
CREATE INDEX events_accepted_turn ON events(
    CASE WHEN event_type='kernel.conversation.turn.accepted' THEN JSON_VALUE(payload_json,'$.turn_id.stringOnly()' RETURNING VARCHAR2(36) NULL ON ERROR) END,
    sequence
)
/
