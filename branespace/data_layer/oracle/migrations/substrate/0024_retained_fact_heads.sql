-- Private derived revision witnesses. Canonical identity and permission events remain truth.
CREATE TABLE local_identity_fact_state (
    singleton NUMBER(19,0) NOT NULL PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(19,0) NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO local_identity_fact_state VALUES (1,0)
/
CREATE TABLE scoped_grant_invalid_state (
    singleton NUMBER(19,0) NOT NULL PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(19,0) NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO scoped_grant_invalid_state VALUES (1,0)
/
CREATE TABLE scoped_grant_fact_state (
    coordinate_key RAW(32) NOT NULL PRIMARY KEY,
    caller_plugin_id CLOB NOT NULL,
    capability_name CLOB NOT NULL,
    risk_class CLOB NOT NULL,
    authority_scope_schema_id CLOB NOT NULL,
    authority_scope_digest CLOB NOT NULL,
    revision NUMBER(19,0) NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807)
)
/
-- The private index is independent of the projection's Python JSON digest.
-- Length framing covers full CLOB values, including empty strings and Unicode;
-- DBMS_CRYPTO hashes CLOBs after native AL32UTF8 conversion. No text is truncated.
CREATE FUNCTION scoped_fact_coordinate (
    p_caller CLOB, p_capability CLOB, p_risk CLOB, p_schema CLOB, p_digest CLOB
) RETURN RAW AUTHID DEFINER DETERMINISTIC IS
    buffer CLOB;
    result RAW(32);
    PROCEDURE append_field(value CLOB) IS
        prefix VARCHAR2(40);
    BEGIN
        IF value IS NULL THEN
            RAISE_APPLICATION_ERROR(-20025, 'Scoped fact selector is unavailable');
        END IF;
        prefix := TO_CHAR(DBMS_LOB.GETLENGTH(value), 'FM99999999999999999999999999999999999999')||':';
        DBMS_LOB.WRITEAPPEND(buffer, LENGTH(prefix), prefix);
        DBMS_LOB.APPEND(buffer, value);
    END;
BEGIN
    DBMS_LOB.CREATETEMPORARY(buffer, TRUE, DBMS_LOB.CALL);
    append_field(p_caller);
    append_field(p_capability);
    append_field(p_risk);
    append_field(p_schema);
    append_field(p_digest);
    result := SYS.DBMS_CRYPTO.HASH(buffer, SYS.DBMS_CRYPTO.HASH_SH256);
    DBMS_LOB.FREETEMPORARY(buffer);
    RETURN result;
EXCEPTION WHEN OTHERS THEN
    IF DBMS_LOB.ISTEMPORARY(buffer)=1 THEN DBMS_LOB.FREETEMPORARY(buffer); END IF;
    RAISE;
END;
/
-- Only owner-executed triggers and maintenance can call this mutator.
CREATE PROCEDURE scoped_fact_touch (
    p_caller CLOB, p_capability CLOB, p_risk CLOB, p_schema CLOB, p_digest CLOB,
    p_existing NUMBER DEFAULT 1, p_event_sequence NUMBER DEFAULT NULL,
    p_projection_key RAW DEFAULT NULL, p_backfill NUMBER DEFAULT 0
) AUTHID DEFINER IS
    coordinate RAW(32);
    present NUMBER;
BEGIN
    SELECT COUNT(*) INTO present FROM scoped_grant_invalid_state WHERE singleton=1;
    IF present<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Scoped fact state is unavailable'); END IF;
    coordinate := scoped_fact_coordinate(p_caller,p_capability,p_risk,p_schema,p_digest);
    UPDATE scoped_grant_fact_state SET revision=revision+1
    WHERE coordinate_key=coordinate
      AND DBMS_LOB.COMPARE(caller_plugin_id,p_caller)=0
      AND DBMS_LOB.COMPARE(capability_name,p_capability)=0
      AND DBMS_LOB.COMPARE(risk_class,p_risk)=0
      AND DBMS_LOB.COMPARE(authority_scope_schema_id,p_schema)=0
      AND DBMS_LOB.COMPARE(authority_scope_digest,p_digest)=0;
    IF SQL%ROWCOUNT=0 THEN
        IF p_existing=1 THEN
            RAISE_APPLICATION_ERROR(-20025, 'Scoped fact state is unavailable');
        END IF;
        IF p_backfill=0 THEN
            SELECT COUNT(*) INTO present FROM dual WHERE EXISTS (
                SELECT 1 FROM scoped_permission_grants
                WHERE DBMS_LOB.COMPARE(caller_plugin_id,p_caller)=0
                  AND DBMS_LOB.COMPARE(capability_name,p_capability)=0
                  AND DBMS_LOB.COMPARE(TO_CLOB(risk_class),p_risk)=0
                  AND DBMS_LOB.COMPARE(authority_scope_schema_id,p_schema)=0
                  AND DBMS_LOB.COMPARE(TO_CLOB(authority_scope_digest),p_digest)=0
                  AND (p_projection_key IS NULL OR coordinate_key<>p_projection_key)
            ) OR EXISTS (
                SELECT 1 FROM events WHERE event_type IN
                    ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')
                  AND (p_event_sequence IS NULL OR sequence<p_event_sequence)
                  AND DBMS_LOB.COMPARE(CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(payload_json,'$.type()')='object' AND JSON_VALUE(payload_json,'$.caller_plugin_id.type()')='string' THEN COALESCE(JSON_VALUE(payload_json,'$.caller_plugin_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,p_caller)=0
                  AND DBMS_LOB.COMPARE(CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(payload_json,'$.type()')='object' AND JSON_VALUE(payload_json,'$.capability_name.type()')='string' THEN COALESCE(JSON_VALUE(payload_json,'$.capability_name.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,p_capability)=0
                  AND DBMS_LOB.COMPARE(CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(payload_json,'$.type()')='object' AND JSON_VALUE(payload_json,'$.risk_class.type()')='string' THEN COALESCE(JSON_VALUE(payload_json,'$.risk_class.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,p_risk)=0
                  AND DBMS_LOB.COMPARE(CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(payload_json,'$.type()')='object' AND JSON_VALUE(payload_json,'$.authority_scope_schema_id.type()')='string' THEN COALESCE(JSON_VALUE(payload_json,'$.authority_scope_schema_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,p_schema)=0
                  AND DBMS_LOB.COMPARE(CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(payload_json,'$.type()')='object' AND JSON_VALUE(payload_json,'$.authority_scope_digest.type()')='string' THEN COALESCE(JSON_VALUE(payload_json,'$.authority_scope_digest.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,p_digest)=0
            );
            IF present<>0 THEN RAISE_APPLICATION_ERROR(-20025, 'Scoped fact state is unavailable'); END IF;
        END IF;
        -- A digest collision with different full fields violates the primary key
        -- and aborts the source mutation. Never overwrite or merge such a key.
        INSERT INTO scoped_grant_fact_state VALUES (
            coordinate,p_caller,p_capability,p_risk,p_schema,p_digest,1
        );
    END IF;
END;
/
-- Backfill the union of exact projection keys and representable canonical keys.
-- The cold canonical decoder still rejects inconsistent or wrong-source facts.
DECLARE
    p_caller CLOB; p_capability CLOB; p_risk CLOB; p_schema CLOB; p_digest CLOB;
BEGIN
    FOR fact IN (SELECT * FROM scoped_permission_grants) LOOP
        scoped_fact_touch(fact.caller_plugin_id,fact.capability_name,TO_CLOB(fact.risk_class),
            fact.authority_scope_schema_id,TO_CLOB(fact.authority_scope_digest),p_existing=>0,p_backfill=>1);
    END LOOP;
    FOR fact IN (SELECT payload_json FROM events WHERE event_type IN
        ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')) LOOP
        SELECT CASE WHEN fact.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(fact.payload_json,'$.type()')='object' AND JSON_VALUE(fact.payload_json,'$.caller_plugin_id.type()')='string' THEN COALESCE(JSON_VALUE(fact.payload_json,'$.caller_plugin_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN fact.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(fact.payload_json,'$.type()')='object' AND JSON_VALUE(fact.payload_json,'$.capability_name.type()')='string' THEN COALESCE(JSON_VALUE(fact.payload_json,'$.capability_name.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN fact.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(fact.payload_json,'$.type()')='object' AND JSON_VALUE(fact.payload_json,'$.risk_class.type()')='string' THEN COALESCE(JSON_VALUE(fact.payload_json,'$.risk_class.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN fact.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(fact.payload_json,'$.type()')='object' AND JSON_VALUE(fact.payload_json,'$.authority_scope_schema_id.type()')='string' THEN COALESCE(JSON_VALUE(fact.payload_json,'$.authority_scope_schema_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN fact.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(fact.payload_json,'$.type()')='object' AND JSON_VALUE(fact.payload_json,'$.authority_scope_digest.type()')='string' THEN COALESCE(JSON_VALUE(fact.payload_json,'$.authority_scope_digest.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END
        INTO p_caller,p_capability,p_risk,p_schema,p_digest FROM dual;
        IF p_caller IS NULL OR p_capability IS NULL OR p_risk IS NULL
            OR p_schema IS NULL OR p_digest IS NULL THEN
            UPDATE scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Scoped fact state is unavailable'); END IF;
        ELSE
            scoped_fact_touch(p_caller,p_capability,p_risk,p_schema,p_digest,p_existing=>0,p_backfill=>1);
        END IF;
    END LOOP;
END;
/
CREATE TRIGGER scoped_grant_fact_change FOR INSERT OR UPDATE OR DELETE ON scoped_permission_grants
COMPOUND TRIGGER
    TYPE fact_record IS RECORD (
        caller CLOB, capability CLOB, risk CLOB, schema_id CLOB, digest CLOB,
        required NUMBER, projection_key RAW(32)
    );
    TYPE facts_type IS TABLE OF fact_record INDEX BY PLS_INTEGER;
    facts facts_type;
    position PLS_INTEGER := 0;
    AFTER EACH ROW IS BEGIN
    IF UPDATING OR DELETING THEN
        position := position+1;
        facts(position) := fact_record(:OLD.caller_plugin_id,:OLD.capability_name,TO_CLOB(:OLD.risk_class),
            :OLD.authority_scope_schema_id,TO_CLOB(:OLD.authority_scope_digest),1,NULL);
    END IF;
    IF INSERTING OR UPDATING THEN
        position := position+1;
        facts(position) := fact_record(:NEW.caller_plugin_id,:NEW.capability_name,TO_CLOB(:NEW.risk_class),
            :NEW.authority_scope_schema_id,TO_CLOB(:NEW.authority_scope_digest),0,:NEW.coordinate_key);
    END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS BEGIN
        FOR i IN 1..position LOOP
            scoped_fact_touch(facts(i).caller,facts(i).capability,facts(i).risk,
                facts(i).schema_id,facts(i).digest,p_existing=>facts(i).required,
                p_projection_key=>facts(i).projection_key);
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER retained_fact_event_change FOR INSERT ON events
COMPOUND TRIGGER
    TYPE fact_record IS RECORD (
        caller CLOB, capability CLOB, risk CLOB, schema_id CLOB, digest CLOB, event_sequence NUMBER
    );
    TYPE facts_type IS TABLE OF fact_record INDEX BY PLS_INTEGER;
    facts facts_type;
    position PLS_INTEGER := 0;
    AFTER EACH ROW IS
        p_caller CLOB; p_capability CLOB; p_risk CLOB; p_schema CLOB; p_digest CLOB;
    BEGIN
    IF :NEW.event_type='kernel.identity.local_initialized.v1' THEN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Identity fact state is unavailable'); END IF;
    ELSIF :NEW.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') THEN
        SELECT CASE WHEN :NEW.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(:NEW.payload_json,'$.type()')='object' AND JSON_VALUE(:NEW.payload_json,'$.caller_plugin_id.type()')='string' THEN COALESCE(JSON_VALUE(:NEW.payload_json,'$.caller_plugin_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN :NEW.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(:NEW.payload_json,'$.type()')='object' AND JSON_VALUE(:NEW.payload_json,'$.capability_name.type()')='string' THEN COALESCE(JSON_VALUE(:NEW.payload_json,'$.capability_name.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN :NEW.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(:NEW.payload_json,'$.type()')='object' AND JSON_VALUE(:NEW.payload_json,'$.risk_class.type()')='string' THEN COALESCE(JSON_VALUE(:NEW.payload_json,'$.risk_class.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN :NEW.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(:NEW.payload_json,'$.type()')='object' AND JSON_VALUE(:NEW.payload_json,'$.authority_scope_schema_id.type()')='string' THEN COALESCE(JSON_VALUE(:NEW.payload_json,'$.authority_scope_schema_id.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END,
            CASE WHEN :NEW.payload_json IS JSON STRICT WITH UNIQUE KEYS AND JSON_VALUE(:NEW.payload_json,'$.type()')='object' AND JSON_VALUE(:NEW.payload_json,'$.authority_scope_digest.type()')='string' THEN COALESCE(JSON_VALUE(:NEW.payload_json,'$.authority_scope_digest.stringOnly()' RETURNING CLOB ERROR ON ERROR),EMPTY_CLOB()) END
        INTO p_caller,p_capability,p_risk,p_schema,p_digest FROM dual;
        IF p_caller IS NULL OR p_capability IS NULL OR p_risk IS NULL
            OR p_schema IS NULL OR p_digest IS NULL THEN
            UPDATE scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Scoped fact state is unavailable'); END IF;
        ELSE
            position := position+1;
            facts(position) := fact_record(p_caller,p_capability,p_risk,p_schema,p_digest,:NEW.sequence);
        END IF;
    END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS BEGIN
        FOR i IN 1..position LOOP
            scoped_fact_touch(facts(i).caller,facts(i).capability,facts(i).risk,
                facts(i).schema_id,facts(i).digest,p_existing=>0,
                p_event_sequence=>facts(i).event_sequence);
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER identity_binding_fact_change AFTER INSERT OR UPDATE OR DELETE ON local_identity_bindings
FOR EACH ROW
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Identity fact state is unavailable'); END IF;
END;
/
-- Oracle marks the cascading child mutating even in the parent's row trigger.
-- Capture old exact candidates before the statement; probe new candidates only
-- after the statement. An old candidate advances the head before its cascade.
CREATE TRIGGER identity_relation_fact_change FOR INSERT OR UPDATE OR DELETE ON relations
COMPOUND TRIGGER
    bound_relation VARCHAR2(512);
    private_space VARCHAR2(512);
    first_owner VARCHAR2(512);
    second_owner VARCHAR2(512);
    changed BOOLEAN := FALSE;
    TYPE relation_ids IS TABLE OF VARCHAR2(512) INDEX BY PLS_INTEGER;
    new_owners relation_ids;
    position PLS_INTEGER := 0;
    PROCEDURE advance_head IS BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Identity fact state is unavailable'); END IF;
        changed:=TRUE;
    END;
    BEFORE STATEMENT IS BEGIN
        SELECT MAX(ownership_relation_id),MAX(private_space_id)
        INTO bound_relation,private_space FROM local_identity_bindings;
        FOR candidate IN (
            SELECT r.id FROM relation_participants p JOIN relations r ON r.id=p.relation_id
            WHERE p.position=2 AND p.role='space' AND p.target_type='brane'
              AND p.target_id=private_space AND r.relation_type='kernel.identity.owns_private_space.v1'
            FETCH FIRST 2 ROWS ONLY
        ) LOOP
            IF first_owner IS NULL THEN first_owner:=candidate.id;
            ELSE second_owner:=candidate.id; END IF;
        END LOOP;
    END BEFORE STATEMENT;
    BEFORE EACH ROW IS BEGIN
        IF NOT changed AND (:OLD.id IN (bound_relation,first_owner,second_owner)
            OR :NEW.id IN (bound_relation,first_owner,second_owner)) THEN
            advance_head;
        END IF;
        IF NOT changed AND (INSERTING OR UPDATING)
            AND :NEW.relation_type='kernel.identity.owns_private_space.v1' THEN
            position:=position+1;
            new_owners(position):=:NEW.id;
        END IF;
    END BEFORE EACH ROW;
    AFTER STATEMENT IS
        present NUMBER;
    BEGIN
        FOR i IN 1..position LOOP
            EXIT WHEN changed;
            SELECT COUNT(*) INTO present FROM relation_participants
            WHERE relation_id=new_owners(i) AND position=2 AND role='space'
              AND target_type='brane' AND target_id=private_space;
            IF present>0 THEN advance_head; END IF;
        END LOOP;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER identity_participant_fact_change FOR INSERT OR UPDATE OR DELETE ON relation_participants
COMPOUND TRIGGER
    bound_relation VARCHAR2(512);
    private_space VARCHAR2(512);
    first_owner VARCHAR2(512);
    second_owner VARCHAR2(512);
    changed BOOLEAN := FALSE;
    parent_cascade BOOLEAN := FALSE;
    mutating_table EXCEPTION;
    PRAGMA EXCEPTION_INIT(mutating_table,-4091);
    BEFORE STATEMENT IS BEGIN
        SELECT MAX(ownership_relation_id),MAX(private_space_id)
        INTO bound_relation,private_space FROM local_identity_bindings;
        FOR candidate IN (
            SELECT r.id FROM relation_participants p JOIN relations r ON r.id=p.relation_id
            WHERE p.position=2 AND p.role='space' AND p.target_type='brane'
              AND p.target_id=private_space AND r.relation_type='kernel.identity.owns_private_space.v1'
            FETCH FIRST 2 ROWS ONLY
        ) LOOP
            IF first_owner IS NULL THEN first_owner:=candidate.id;
            ELSE second_owner:=candidate.id; END IF;
        END LOOP;
    EXCEPTION WHEN mutating_table THEN
        -- The closed catalog has one such nesting: an ON DELETE CASCADE from
        -- relations. Its BEFORE-row trigger already advanced this exact head.
        -- No other native error or non-delete mutation is suppressed.
        IF NOT DELETING THEN RAISE; END IF;
        parent_cascade:=TRUE;
    END BEFORE STATEMENT;
    AFTER EACH ROW IS
        present NUMBER;
    BEGIN
        IF NOT parent_cascade AND NOT changed THEN
            IF :OLD.relation_id IN (bound_relation,first_owner,second_owner)
                OR :NEW.relation_id IN (bound_relation,first_owner,second_owner) THEN
                changed:=TRUE;
            ELSIF (:OLD.position=2 AND :OLD.role='space' AND :OLD.target_type='brane'
                    AND :OLD.target_id=private_space)
                OR (:NEW.position=2 AND :NEW.role='space' AND :NEW.target_type='brane'
                    AND :NEW.target_id=private_space) THEN
                SELECT COUNT(*) INTO present FROM relations
                WHERE relation_type='kernel.identity.owns_private_space.v1'
                  AND id IN (:OLD.relation_id,:NEW.relation_id);
                changed:=present>0;
            END IF;
        END IF;
    END AFTER EACH ROW;
    AFTER STATEMENT IS BEGIN
        IF changed THEN
            UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
            IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Identity fact state is unavailable'); END IF;
        END IF;
    END AFTER STATEMENT;
END;
/
CREATE TRIGGER identity_brane_fact_change AFTER INSERT OR UPDATE OR DELETE ON branes
FOR EACH ROW
DECLARE present NUMBER;
BEGIN
    SELECT COUNT(*) INTO present FROM local_identity_bindings
    WHERE principal_id IN (:OLD.id,:NEW.id) OR private_space_id IN (:OLD.id,:NEW.id);
    IF present>0 THEN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20025, 'Identity fact state is unavailable'); END IF;
    END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_08E0AC890420 BEFORE INSERT OR UPDATE OR DELETE ON LOCAL_IDENTITY_FACT_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_95C09F75C989 BEFORE INSERT OR UPDATE OR DELETE ON SCOPED_GRANT_FACT_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_28F30D579D83 BEFORE INSERT OR UPDATE OR DELETE ON SCOPED_GRANT_INVALID_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
