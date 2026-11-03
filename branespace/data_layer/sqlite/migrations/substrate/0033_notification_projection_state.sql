-- Physical evidence remains independent of the app-owned completion marker.
CREATE TABLE notification_projection_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    actual_notices INTEGER NOT NULL CHECK(typeof(actual_notices)='integer' AND actual_notices>=0),
    actual_attention INTEGER NOT NULL CHECK(typeof(actual_attention)='integer' AND actual_attention>=0),
    actual_inbox INTEGER NOT NULL CHECK(typeof(actual_inbox)='integer' AND actual_inbox>=0),
    actual_unread INTEGER NOT NULL CHECK(typeof(actual_unread)='integer' AND actual_unread>=0)
);
INSERT INTO notification_projection_state
SELECT 1,(SELECT COUNT(*) FROM notifications),(SELECT COUNT(*) FROM notification_attention),
    (SELECT COUNT(*) FROM notification_attention WHERE dismissed_event_sequence IS NULL),
    (SELECT COUNT(*) FROM notification_attention
        WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL);

ALTER TABLE notification_attention ADD COLUMN published_event_sequence INTEGER NOT NULL DEFAULT 0;
UPDATE notification_attention SET published_event_sequence=(
    SELECT published_event_sequence FROM notifications n
    WHERE n.notification_id=notification_attention.notification_id
);
ALTER TABLE notification_attention ADD COLUMN inbox_state INTEGER
    GENERATED ALWAYS AS (dismissed_event_sequence IS NULL) VIRTUAL;
ALTER TABLE notification_attention ADD COLUMN unread_state INTEGER
    GENERATED ALWAYS AS (read_event_sequence IS NULL AND dismissed_event_sequence IS NULL) VIRTUAL;
CREATE INDEX notification_inbox_order ON notification_attention(inbox_state,published_event_sequence DESC);
CREATE INDEX notification_unread_order ON notification_attention(unread_state,published_event_sequence DESC);
CREATE INDEX notification_history_order ON notification_attention(published_event_sequence DESC);

-- SQLite REPLACE need not run delete triggers. Refuse replacement syntax rather
-- than let it bypass physical cardinality; ordinary attention changes use UPDATE.
CREATE TRIGGER notification_notice_insert_unique BEFORE INSERT ON notifications
BEGIN
    SELECT CASE WHEN EXISTS(SELECT 1 FROM notifications n
        WHERE n.notification_id=NEW.notification_id
        OR n.published_event_sequence=NEW.published_event_sequence
        OR (n.source_kind=NEW.source_kind AND n.source_id=NEW.source_id AND n.source_key=NEW.source_key))
        THEN RAISE(ABORT,'notification publication already exists') END;
END;
CREATE TRIGGER notification_order_insert BEFORE INSERT ON notification_attention
BEGIN
    SELECT CASE WHEN EXISTS(SELECT 1 FROM notification_attention WHERE notification_id=NEW.notification_id)
        THEN RAISE(ABORT,'notification attention already exists') END;
    SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM notifications n
        WHERE n.notification_id=NEW.notification_id
        AND n.published_event_sequence=NEW.published_event_sequence)
        THEN RAISE(ABORT,'notification publication order differs from its source') END;
END;
CREATE TRIGGER notification_order_update BEFORE UPDATE ON notification_attention
BEGIN
    SELECT CASE WHEN NEW.notification_id IS NOT OLD.notification_id
        THEN RAISE(ABORT,'notification attention identity is immutable') END;
    SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM notifications n
        WHERE n.notification_id=NEW.notification_id
        AND n.published_event_sequence=NEW.published_event_sequence)
        THEN RAISE(ABORT,'notification publication order differs from its source') END;
END;
CREATE TRIGGER notification_order_notice_update BEFORE UPDATE ON notifications
BEGIN
    SELECT CASE WHEN NEW.notification_id IS NOT OLD.notification_id
        OR NEW.published_event_sequence IS NOT OLD.published_event_sequence
        OR NEW.source_kind IS NOT OLD.source_kind OR NEW.source_id IS NOT OLD.source_id
        OR NEW.source_key IS NOT OLD.source_key
        THEN RAISE(ABORT,'notification publication identity is immutable') END;
    SELECT CASE WHEN EXISTS(SELECT 1 FROM notification_attention a
        WHERE a.notification_id=OLD.notification_id
        AND (a.notification_id<>NEW.notification_id
             OR a.published_event_sequence<>NEW.published_event_sequence))
        THEN RAISE(ABORT,'notification publication order differs from its source') END;
END;

CREATE TRIGGER notification_state_notice_insert AFTER INSERT ON notifications
BEGIN
    UPDATE notification_projection_state SET actual_notices=actual_notices+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification physical state is unavailable') END;
END;
CREATE TRIGGER notification_state_notice_delete AFTER DELETE ON notifications
BEGIN
    UPDATE notification_projection_state SET actual_notices=actual_notices-1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification physical state is unavailable') END;
END;
CREATE TRIGGER notification_state_attention_insert AFTER INSERT ON notification_attention
BEGIN
    UPDATE notification_projection_state SET actual_attention=actual_attention+1,
        actual_inbox=actual_inbox+NEW.inbox_state,
        actual_unread=actual_unread+NEW.unread_state WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification physical state is unavailable') END;
END;
CREATE TRIGGER notification_state_attention_update AFTER UPDATE ON notification_attention
BEGIN
    UPDATE notification_projection_state SET actual_inbox=actual_inbox+NEW.inbox_state-OLD.inbox_state,
        actual_unread=actual_unread+NEW.unread_state-OLD.unread_state WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification physical state is unavailable') END;
END;
CREATE TRIGGER notification_state_attention_delete AFTER DELETE ON notification_attention
BEGIN
    UPDATE notification_projection_state SET actual_attention=actual_attention-1,
        actual_inbox=actual_inbox-OLD.inbox_state,
        actual_unread=actual_unread-OLD.unread_state WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification physical state is unavailable') END;
END;
