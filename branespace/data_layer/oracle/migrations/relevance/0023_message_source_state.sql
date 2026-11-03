-- Derived eligible-message cardinality; canonical events and corpus revisions are unchanged.
CREATE TABLE conversation_relevance_state (
    singleton NUMBER(19,0) NOT NULL PRIMARY KEY CHECK (singleton=1),
    eligible_count NUMBER(19,0) NOT NULL CHECK (eligible_count BETWEEN 0 AND 9223372036854775807),
    projection_revision NUMBER(19,0) NOT NULL CHECK (projection_revision BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO conversation_relevance_state
SELECT 1, COUNT(*), 0 FROM conversation_relevance_messages WHERE eligible=1
/
CREATE TRIGGER message_source_state_change AFTER INSERT OR UPDATE OR DELETE ON conversation_relevance_messages FOR EACH ROW
DECLARE delta NUMBER(19,0);
BEGIN
    IF INSERTING THEN delta := :NEW.eligible;
    ELSIF DELETING THEN delta := -:OLD.eligible;
    ELSE delta := :NEW.eligible-:OLD.eligible;
    END IF;
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+delta, projection_revision=projection_revision+1
    WHERE singleton=1;
    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20024, 'message source state is unavailable'); END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_32CCE43B36AE BEFORE INSERT OR UPDATE OR DELETE ON CONVERSATION_RELEVANCE_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
