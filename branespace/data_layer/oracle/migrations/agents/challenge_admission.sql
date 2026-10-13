-- Shared challenge admission: exact tuples across both profiles and at most 256 active rows.
-- Compound triggers keep aggregate reads outside Oracle's mutating-row phase.
CREATE TRIGGER direct_challenge_admission
FOR INSERT OR UPDATE ON computer_supervised_challenges
COMPOUND TRIGGER
    TYPE captured_row IS RECORD (challenge_id VARCHAR2(36), authority_scope CLOB, resource_id VARCHAR2(71));
    TYPE captured_rows IS TABLE OF captured_row INDEX BY PLS_INTEGER;
    captured captured_rows; captured_count PLS_INTEGER:=0;
    PROCEDURE require_limit IS
        active_count NUMBER;
    BEGIN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
            +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
            INTO active_count FROM dual;
        IF active_count>256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
    END;
    BEFORE STATEMENT IS
        active_count NUMBER;
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20021,'Challenge writer gate is unavailable'); END IF;
            IF INSERTING THEN
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
                    INTO active_count FROM dual;
                IF active_count>=256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
            END IF;
        END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            IF INSERTING OR :NEW.state IN ('prepared','approved') THEN
                captured_count:=captured_count+1;
                captured(captured_count).challenge_id:=:NEW.challenge_id;
                captured(captured_count).authority_scope:=:NEW.authority_scope;
                captured(captured_count).resource_id:=:NEW.physical_resource_lock_id;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        matches NUMBER; scope_value CLOB; resource_value VARCHAR2(71); identity_value VARCHAR2(36);
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            require_limit;
            FOR i IN 1..captured_count LOOP
                scope_value:=captured(i).authority_scope;
                resource_value:=captured(i).resource_id;
                identity_value:=captured(i).challenge_id;
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND challenge_id<>identity_value
                            AND state IN ('prepared','approved') AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND state IN ('prepared','approved')
                            AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    INTO matches FROM dual;
                IF matches<>0 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge tuple is already active'); END IF;
            END LOOP;
        END IF;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER sequential_challenge_admission
FOR INSERT OR UPDATE ON agent_run_sequential_supervised_challenges
COMPOUND TRIGGER
    TYPE captured_row IS RECORD (challenge_id VARCHAR2(36), authority_scope CLOB, resource_id VARCHAR2(71));
    TYPE captured_rows IS TABLE OF captured_row INDEX BY PLS_INTEGER;
    captured captured_rows; captured_count PLS_INTEGER:=0;
    PROCEDURE require_limit IS
        active_count NUMBER;
    BEGIN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
            +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
            INTO active_count FROM dual;
        IF active_count>256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
    END;
    BEFORE STATEMENT IS
        active_count NUMBER;
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20021,'Challenge writer gate is unavailable'); END IF;
            IF INSERTING THEN
                SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
                    +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
                    INTO active_count FROM dual;
                IF active_count>=256 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge active limit reached'); END IF;
            END IF;
        END IF;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            IF INSERTING OR :NEW.state IN ('prepared','approved') THEN
                captured_count:=captured_count+1;
                captured(captured_count).challenge_id:=:NEW.challenge_id;
                captured(captured_count).authority_scope:=:NEW.authority_scope;
                captured(captured_count).resource_id:=:NEW.physical_resource_lock_id;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS
        matches NUMBER; scope_value CLOB; resource_value VARCHAR2(71); identity_value VARCHAR2(36);
    BEGIN
        IF INSERTING OR UPDATING('AUTHORITY_SCOPE') OR UPDATING('PHYSICAL_RESOURCE_LOCK_ID') OR UPDATING('STATE') THEN
            require_limit;
            FOR i IN 1..captured_count LOOP
                scope_value:=captured(i).authority_scope;
                resource_value:=captured(i).resource_id;
                identity_value:=captured(i).challenge_id;
                SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND challenge_id<>identity_value
                            AND state IN ('prepared','approved') AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    +(SELECT COUNT(*) FROM computer_supervised_challenges
                        WHERE physical_resource_lock_id=resource_value AND state IN ('prepared','approved')
                            AND DBMS_LOB.COMPARE(authority_scope,scope_value)=0)
                    INTO matches FROM dual;
                IF matches<>0 THEN RAISE_APPLICATION_ERROR(-20021,'Shared challenge tuple is already active'); END IF;
            END LOOP;
        END IF;
    END AFTER STATEMENT;
END;
/
