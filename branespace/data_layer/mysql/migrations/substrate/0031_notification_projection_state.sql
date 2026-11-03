-- Independent physical cardinality; notifications remain canonical event projections.
CREATE TABLE notification_projection_state (
    singleton TINYINT PRIMARY KEY CHECK(singleton=1),
    actual_notices BIGINT NOT NULL CHECK(actual_notices>=0),
    actual_attention BIGINT NOT NULL CHECK(actual_attention>=0),
    actual_inbox BIGINT NOT NULL CHECK(actual_inbox>=0),
    actual_unread BIGINT NOT NULL CHECK(actual_unread>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO notification_projection_state
SELECT 1,(SELECT COUNT(*) FROM notifications),(SELECT COUNT(*) FROM notification_attention),
    (SELECT COUNT(*) FROM notification_attention WHERE dismissed_event_sequence IS NULL),
    (SELECT COUNT(*) FROM notification_attention WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL)
/
ALTER TABLE notification_attention ADD COLUMN published_event_sequence BIGINT NOT NULL DEFAULT 0
/
UPDATE notification_attention a JOIN notifications n ON n.notification_id=a.notification_id
SET a.published_event_sequence=n.published_event_sequence
/
ALTER TABLE notification_attention
    ADD COLUMN inbox_state TINYINT GENERATED ALWAYS AS (dismissed_event_sequence IS NULL) VIRTUAL,
    ADD COLUMN unread_state TINYINT GENERATED ALWAYS AS (read_event_sequence IS NULL AND dismissed_event_sequence IS NULL) VIRTUAL
/
CREATE INDEX notification_inbox_order ON notification_attention(inbox_state,published_event_sequence DESC)
/
CREATE INDEX notification_unread_order ON notification_attention(unread_state,published_event_sequence DESC)
/
CREATE INDEX notification_history_order ON notification_attention(published_event_sequence DESC)
/
CREATE TRIGGER notification_order_insert BEFORE INSERT ON notification_attention FOR EACH ROW
BEGIN
    IF NOT EXISTS(SELECT 1 FROM notifications n WHERE n.notification_id=NEW.notification_id
        AND n.published_event_sequence=NEW.published_event_sequence) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification publication order differs from its source';
    END IF;
END
/
CREATE TRIGGER notification_order_update BEFORE UPDATE ON notification_attention FOR EACH ROW
BEGIN
    IF NOT EXISTS(SELECT 1 FROM notifications n WHERE n.notification_id=NEW.notification_id
        AND n.published_event_sequence=NEW.published_event_sequence) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification publication order differs from its source';
    END IF;
END
/
CREATE TRIGGER notification_order_notice_update BEFORE UPDATE ON notifications FOR EACH ROW
BEGIN
    IF EXISTS(SELECT 1 FROM notification_attention a WHERE a.notification_id=OLD.notification_id
        AND (a.notification_id<>NEW.notification_id OR a.published_event_sequence<>NEW.published_event_sequence)) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification publication order differs from its source';
    END IF;
END
/
CREATE TRIGGER notification_state_notice_insert AFTER INSERT ON notifications FOR EACH ROW
BEGIN
    UPDATE notification_projection_state SET actual_notices=actual_notices+1 WHERE singleton=1;
    IF ROW_COUNT()=0 AND NOT EXISTS(SELECT 1 FROM notification_projection_state WHERE singleton=1) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification physical state is unavailable';
    END IF;
END
/
CREATE TRIGGER notification_state_notice_delete AFTER DELETE ON notifications FOR EACH ROW
BEGIN
    UPDATE notification_projection_state SET actual_notices=actual_notices-1 WHERE singleton=1;
    IF ROW_COUNT()=0 AND NOT EXISTS(SELECT 1 FROM notification_projection_state WHERE singleton=1) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification physical state is unavailable';
    END IF;
END
/
CREATE TRIGGER notification_state_attention_insert AFTER INSERT ON notification_attention FOR EACH ROW
BEGIN
    UPDATE notification_projection_state SET actual_attention=actual_attention+1,
        actual_inbox=actual_inbox+(NEW.dismissed_event_sequence IS NULL),
        actual_unread=actual_unread+(NEW.read_event_sequence IS NULL AND NEW.dismissed_event_sequence IS NULL) WHERE singleton=1;
    IF ROW_COUNT()=0 AND NOT EXISTS(SELECT 1 FROM notification_projection_state WHERE singleton=1) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification physical state is unavailable';
    END IF;
END
/
CREATE TRIGGER notification_state_attention_delete AFTER DELETE ON notification_attention FOR EACH ROW
BEGIN
    UPDATE notification_projection_state SET actual_attention=actual_attention-1,
        actual_inbox=actual_inbox-(OLD.dismissed_event_sequence IS NULL),
        actual_unread=actual_unread-(OLD.read_event_sequence IS NULL AND OLD.dismissed_event_sequence IS NULL) WHERE singleton=1;
    IF ROW_COUNT()=0 AND NOT EXISTS(SELECT 1 FROM notification_projection_state WHERE singleton=1) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification physical state is unavailable';
    END IF;
END
/
CREATE TRIGGER notification_state_attention_update AFTER UPDATE ON notification_attention FOR EACH ROW
BEGIN
    UPDATE notification_projection_state SET actual_inbox=actual_inbox+(NEW.dismissed_event_sequence IS NULL)-(OLD.dismissed_event_sequence IS NULL),
        actual_unread=actual_unread+(NEW.read_event_sequence IS NULL AND NEW.dismissed_event_sequence IS NULL)
            -(OLD.read_event_sequence IS NULL AND OLD.dismissed_event_sequence IS NULL) WHERE singleton=1;
    IF ROW_COUNT()=0 AND NOT EXISTS(SELECT 1 FROM notification_projection_state WHERE singleton=1) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20031,MESSAGE_TEXT='Notification physical state is unavailable';
    END IF;
END
/
CREATE TRIGGER mysql_changed_3b9ae4050d5c99d7 BEFORE INSERT ON notification_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_fd2f679f649950e3 BEFORE UPDATE ON notification_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_39300f066bba62c2 BEFORE DELETE ON notification_projection_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
