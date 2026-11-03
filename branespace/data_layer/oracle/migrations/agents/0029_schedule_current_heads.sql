-- Preserve the existing exact UUID-or-NULL canonical inventory grouping.
CREATE TABLE scheduled_current_events (
    kind VARCHAR2(10 CHAR) NOT NULL CHECK(kind IN ('schedule','occurrence')),
    record_key VARCHAR2(36 CHAR) NOT NULL,
    record_id VARCHAR2(36 CHAR),
    latest_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    event_sequence NUMBER(19) NOT NULL,
    state VARCHAR2(64 CHAR),
    ordering VARCHAR2(64 CHAR),
    definition_id VARCHAR2(36 CHAR),
    turn_id VARCHAR2(36 CHAR),
    CONSTRAINT scheduled_current_pk PRIMARY KEY(kind,record_key)
)
/
CREATE INDEX scheduled_current_selection ON scheduled_current_events(kind,state,ordering,record_id)
/
CREATE INDEX scheduled_current_turn ON scheduled_current_events(kind,turn_id,ordering,record_id)
/
CREATE INDEX events_scheduled_schedule_head ON events(event_type,JSON_VALUE(payload_json,'$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR),sequence)
/
INSERT INTO scheduled_current_events
SELECT 'schedule',COALESCE(record_id,'#'),record_id,id,sequence,state,ordering,definition_id,turn_id FROM (
    SELECT id,sequence,CASE WHEN JSON_EXISTS(payload_json, '$?(@.schedule_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS record_id,
        JSON_VALUE(payload_json,'$.state' RETURNING VARCHAR2(64) NULL ON ERROR) AS state,JSON_VALUE(payload_json,'$.next_at' RETURNING VARCHAR2(64) NULL ON ERROR) AS ordering,
        CASE WHEN JSON_EXISTS(payload_json, '$?(@.definition_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS definition_id,CASE WHEN JSON_EXISTS(payload_json, '$?(@.turn_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS turn_id,
        ROW_NUMBER() OVER(PARTITION BY CASE WHEN JSON_EXISTS(payload_json, '$?(@.schedule_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR) END ORDER BY sequence DESC) AS current_rank
    FROM events WHERE event_type='kernel.scheduling.schedule'
) WHERE current_rank=1
/
CREATE TRIGGER scheduled_current_schedule_insert
FOR INSERT ON events COMPOUND TRIGGER
    TYPE count_list IS TABLE OF PLS_INTEGER INDEX BY VARCHAR2(36);
    TYPE flag_list IS TABLE OF BOOLEAN INDEX BY VARCHAR2(36);
    incoming count_list;
    created flag_list;
    AFTER EACH ROW IS
        selected_id VARCHAR2(36); selected_key VARCHAR2(36);
        selected_state VARCHAR2(64); selected_ordering VARCHAR2(64);
        selected_definition VARCHAR2(36); selected_turn VARCHAR2(36); present NUMBER;
    BEGIN
        IF :NEW.event_type='kernel.scheduling.schedule' THEN
            SELECT CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.schedule_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR) END,JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(64) NULL ON ERROR),JSON_VALUE(:NEW.payload_json,'$.next_at' RETURNING VARCHAR2(64) NULL ON ERROR),
                CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.definition_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR) END,CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.turn_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR) END
            INTO selected_id,selected_state,selected_ordering,selected_definition,selected_turn FROM dual;
            selected_key:=COALESCE(selected_id,'#');
            IF NOT incoming.EXISTS(selected_key) THEN
                incoming(selected_key):=0; created(selected_key):=FALSE;
            END IF;
            incoming(selected_key):=incoming(selected_key)+1;
            UPDATE scheduled_current_events SET latest_event_id=:NEW.id,event_sequence=:NEW.sequence,
                state=selected_state,ordering=selected_ordering,definition_id=selected_definition,turn_id=selected_turn
            WHERE kind='schedule' AND record_key=selected_key AND event_sequence<:NEW.sequence;
            IF SQL%ROWCOUNT=0 THEN
                SELECT COUNT(*) INTO present FROM scheduled_current_events
                WHERE kind='schedule' AND record_key=selected_key;
                IF present=0 THEN
                    BEGIN
                        INSERT INTO scheduled_current_events VALUES (
                            'schedule',selected_key,selected_id,:NEW.id,:NEW.sequence,
                            selected_state,selected_ordering,selected_definition,selected_turn);
                        created(selected_key):=TRUE;
                    EXCEPTION WHEN DUP_VAL_ON_INDEX THEN
                        -- This table's only unique constraint is its exact head key.
                        -- A concurrent creator owns that same key; never overwrite a newer event.
                        UPDATE scheduled_current_events SET latest_event_id=:NEW.id,event_sequence=:NEW.sequence,
                state=selected_state,ordering=selected_ordering,definition_id=selected_definition,turn_id=selected_turn
            WHERE kind='schedule' AND record_key=selected_key AND event_sequence<:NEW.sequence;
                    END;
                END IF;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        selected_key VARCHAR2(36); represented NUMBER;
    BEGIN
        selected_key:=incoming.FIRST;
        WHILE selected_key IS NOT NULL LOOP
            IF created(selected_key) THEN
                IF selected_key='#' THEN
                    SELECT COUNT(*) INTO represented FROM events
                    WHERE event_type='kernel.scheduling.schedule' AND (CASE WHEN JSON_EXISTS(payload_json, '$?(@.schedule_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR) END) IS NULL;
                ELSE
                    SELECT COUNT(*) INTO represented FROM events
                    WHERE event_type='kernel.scheduling.schedule' AND JSON_VALUE(payload_json,'$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR)=selected_key
                    AND (CASE WHEN JSON_EXISTS(payload_json, '$?(@.schedule_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR) END)=selected_key;
                END IF;
                IF represented<>incoming(selected_key) THEN
                    RAISE_APPLICATION_ERROR(-20029,'Schedule current-event projection is unavailable');
                END IF;
            END IF;
            selected_key:=incoming.NEXT(selected_key);
        END LOOP;
    END AFTER STATEMENT;
END;

/
CREATE INDEX events_scheduled_occurrence_head ON events(event_type,JSON_VALUE(payload_json,'$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR),sequence)
/
INSERT INTO scheduled_current_events
SELECT 'occurrence',COALESCE(record_id,'#'),record_id,id,sequence,state,ordering,definition_id,turn_id FROM (
    SELECT id,sequence,CASE WHEN JSON_EXISTS(payload_json, '$?(@.occurrence_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS record_id,
        JSON_VALUE(payload_json,'$.state' RETURNING VARCHAR2(64) NULL ON ERROR) AS state,JSON_VALUE(payload_json,'$.due_at' RETURNING VARCHAR2(64) NULL ON ERROR) AS ordering,
        CASE WHEN JSON_EXISTS(payload_json, '$?(@.definition_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS definition_id,CASE WHEN JSON_EXISTS(payload_json, '$?(@.turn_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR) END AS turn_id,
        ROW_NUMBER() OVER(PARTITION BY CASE WHEN JSON_EXISTS(payload_json, '$?(@.occurrence_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR) END ORDER BY sequence DESC) AS current_rank
    FROM events WHERE event_type='kernel.scheduling.occurrence'
) WHERE current_rank=1
/
CREATE TRIGGER scheduled_current_occurrence_insert
FOR INSERT ON events COMPOUND TRIGGER
    TYPE count_list IS TABLE OF PLS_INTEGER INDEX BY VARCHAR2(36);
    TYPE flag_list IS TABLE OF BOOLEAN INDEX BY VARCHAR2(36);
    incoming count_list;
    created flag_list;
    AFTER EACH ROW IS
        selected_id VARCHAR2(36); selected_key VARCHAR2(36);
        selected_state VARCHAR2(64); selected_ordering VARCHAR2(64);
        selected_definition VARCHAR2(36); selected_turn VARCHAR2(36); present NUMBER;
    BEGIN
        IF :NEW.event_type='kernel.scheduling.occurrence' THEN
            SELECT CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.occurrence_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR) END,JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(64) NULL ON ERROR),JSON_VALUE(:NEW.payload_json,'$.due_at' RETURNING VARCHAR2(64) NULL ON ERROR),
                CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.definition_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.definition_id' RETURNING VARCHAR2(36) NULL ON ERROR) END,CASE WHEN JSON_EXISTS(:NEW.payload_json, '$?(@.turn_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(:NEW.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(:NEW.payload_json, '$.turn_id' RETURNING VARCHAR2(36) NULL ON ERROR) END
            INTO selected_id,selected_state,selected_ordering,selected_definition,selected_turn FROM dual;
            selected_key:=COALESCE(selected_id,'#');
            IF NOT incoming.EXISTS(selected_key) THEN
                incoming(selected_key):=0; created(selected_key):=FALSE;
            END IF;
            incoming(selected_key):=incoming(selected_key)+1;
            UPDATE scheduled_current_events SET latest_event_id=:NEW.id,event_sequence=:NEW.sequence,
                state=selected_state,ordering=selected_ordering,definition_id=selected_definition,turn_id=selected_turn
            WHERE kind='occurrence' AND record_key=selected_key AND event_sequence<:NEW.sequence;
            IF SQL%ROWCOUNT=0 THEN
                SELECT COUNT(*) INTO present FROM scheduled_current_events
                WHERE kind='occurrence' AND record_key=selected_key;
                IF present=0 THEN
                    BEGIN
                        INSERT INTO scheduled_current_events VALUES (
                            'occurrence',selected_key,selected_id,:NEW.id,:NEW.sequence,
                            selected_state,selected_ordering,selected_definition,selected_turn);
                        created(selected_key):=TRUE;
                    EXCEPTION WHEN DUP_VAL_ON_INDEX THEN
                        -- This table's only unique constraint is its exact head key.
                        -- A concurrent creator owns that same key; never overwrite a newer event.
                        UPDATE scheduled_current_events SET latest_event_id=:NEW.id,event_sequence=:NEW.sequence,
                state=selected_state,ordering=selected_ordering,definition_id=selected_definition,turn_id=selected_turn
            WHERE kind='occurrence' AND record_key=selected_key AND event_sequence<:NEW.sequence;
                    END;
                END IF;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        selected_key VARCHAR2(36); represented NUMBER;
    BEGIN
        selected_key:=incoming.FIRST;
        WHILE selected_key IS NOT NULL LOOP
            IF created(selected_key) THEN
                IF selected_key='#' THEN
                    SELECT COUNT(*) INTO represented FROM events
                    WHERE event_type='kernel.scheduling.occurrence' AND (CASE WHEN JSON_EXISTS(payload_json, '$?(@.occurrence_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR) END) IS NULL;
                ELSE
                    SELECT COUNT(*) INTO represented FROM events
                    WHERE event_type='kernel.scheduling.occurrence' AND JSON_VALUE(payload_json,'$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR)=selected_key
                    AND (CASE WHEN JSON_EXISTS(payload_json, '$?(@.occurrence_id.type() == "string")') AND REGEXP_LIKE(JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN JSON_VALUE(payload_json, '$.occurrence_id' RETURNING VARCHAR2(36) NULL ON ERROR) END)=selected_key;
                END IF;
                IF represented<>incoming(selected_key) THEN
                    RAISE_APPLICATION_ERROR(-20029,'Schedule current-event projection is unavailable');
                END IF;
            END IF;
            selected_key:=incoming.NEXT(selected_key);
        END LOOP;
    END AFTER STATEMENT;
END;

/
CREATE TRIGGER ORACLE_CHANGED_56F5C32875A8 BEFORE INSERT OR UPDATE OR DELETE ON SCHEDULED_CURRENT_EVENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
