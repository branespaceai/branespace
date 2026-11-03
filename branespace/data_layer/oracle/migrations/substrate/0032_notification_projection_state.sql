-- Physical notification evidence is independent of the application completion marker.
CREATE TABLE notification_projection_state (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    actual_notices NUMBER(19) NOT NULL CHECK (actual_notices BETWEEN 0 AND 9223372036854775807),
    actual_attention NUMBER(19) NOT NULL CHECK (actual_attention BETWEEN 0 AND 9223372036854775807),
    actual_inbox NUMBER(19) NOT NULL CHECK (actual_inbox BETWEEN 0 AND 9223372036854775807),
    actual_unread NUMBER(19) NOT NULL CHECK (actual_unread BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO notification_projection_state
SELECT 1,(SELECT COUNT(*) FROM notifications),(SELECT COUNT(*) FROM notification_attention),
    (SELECT COUNT(*) FROM notification_attention WHERE dismissed_event_sequence IS NULL),
    (SELECT COUNT(*) FROM notification_attention WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL)
FROM dual
/
BEGIN
    EXECUTE IMMEDIATE q'~ALTER TABLE notification_attention ADD published_event_sequence NUMBER(19)~';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_AF520B997A41 COMPILE';
    EXECUTE IMMEDIATE q'~UPDATE notification_attention a SET published_event_sequence=(
    SELECT n.published_event_sequence FROM notifications n WHERE n.notification_id=a.notification_id)~';
    EXECUTE IMMEDIATE q'~ALTER TABLE notification_attention MODIFY published_event_sequence NOT NULL~';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_AF520B997A41 COMPILE';
    EXECUTE IMMEDIATE q'~ALTER TABLE notification_attention ADD (
    inbox_state NUMBER(1) GENERATED ALWAYS AS (CASE WHEN dismissed_event_sequence IS NULL THEN 1 ELSE 0 END) VIRTUAL,
    unread_state NUMBER(1) GENERATED ALWAYS AS (CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN 1 ELSE 0 END) VIRTUAL)~';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_AF520B997A41 COMPILE';
END;
/
CREATE INDEX notification_inbox_order ON notification_attention(inbox_state,published_event_sequence DESC)
/
CREATE INDEX notification_unread_order ON notification_attention(unread_state,published_event_sequence DESC)
/
CREATE INDEX notification_history_order ON notification_attention(published_event_sequence DESC)
/
CREATE OR REPLACE TRIGGER notification_order_attention
BEFORE INSERT OR UPDATE ON notification_attention
FOR EACH ROW
DECLARE present_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO present_count FROM notifications n
    WHERE n.notification_id=:NEW.notification_id AND n.published_event_sequence=:NEW.published_event_sequence;
    IF present_count<>1 THEN RAISE_APPLICATION_ERROR(-20070,'Notification publication coordinate differs'); END IF;
END;
/
CREATE OR REPLACE TRIGGER notification_order_notice
BEFORE UPDATE ON notifications
FOR EACH ROW
DECLARE changed_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO changed_count FROM notification_attention a
    WHERE a.notification_id=:OLD.notification_id
    AND (a.notification_id<>:NEW.notification_id OR a.published_event_sequence<>:NEW.published_event_sequence);
    IF changed_count<>0 THEN RAISE_APPLICATION_ERROR(-20070,'Notification publication coordinate differs'); END IF;
END;
/
CREATE OR REPLACE TRIGGER notification_state_notice
AFTER INSERT OR DELETE ON notifications
FOR EACH ROW
DECLARE delta NUMBER;
BEGIN
    IF INSERTING THEN delta:=1; ELSE delta:=-1; END IF;
    UPDATE notification_projection_state SET actual_notices=actual_notices+delta WHERE singleton=1;
    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20070,'Notification physical state is unavailable'); END IF;
END;
/
CREATE OR REPLACE TRIGGER notification_state_attention
AFTER INSERT OR UPDATE OR DELETE ON notification_attention
FOR EACH ROW
DECLARE attention_delta NUMBER:=0; inbox_delta NUMBER:=0; unread_delta NUMBER:=0;
BEGIN
    IF INSERTING OR UPDATING THEN
        IF INSERTING THEN attention_delta:=1; END IF;
        IF :NEW.dismissed_event_sequence IS NULL THEN
            inbox_delta:=inbox_delta+1;
            IF :NEW.read_event_sequence IS NULL THEN unread_delta:=unread_delta+1; END IF;
        END IF;
    END IF;
    IF DELETING OR UPDATING THEN
        IF DELETING THEN attention_delta:=-1; END IF;
        IF :OLD.dismissed_event_sequence IS NULL THEN
            inbox_delta:=inbox_delta-1;
            IF :OLD.read_event_sequence IS NULL THEN unread_delta:=unread_delta-1; END IF;
        END IF;
    END IF;
    UPDATE notification_projection_state SET actual_attention=actual_attention+attention_delta,
        actual_inbox=actual_inbox+inbox_delta,actual_unread=actual_unread+unread_delta WHERE singleton=1;
    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20070,'Notification physical state is unavailable'); END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_668A28053163 BEFORE INSERT OR UPDATE OR DELETE ON notification_projection_state BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
