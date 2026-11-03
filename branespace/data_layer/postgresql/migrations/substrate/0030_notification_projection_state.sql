-- Independent physical evidence, not the application-owned completion marker.
CREATE TABLE notification_projection_state (
    singleton SMALLINT PRIMARY KEY CHECK(singleton=1),
    actual_notices BIGINT NOT NULL CHECK(actual_notices>=0),
    actual_attention BIGINT NOT NULL CHECK(actual_attention>=0),
    actual_inbox BIGINT NOT NULL CHECK(actual_inbox>=0),
    actual_unread BIGINT NOT NULL CHECK(actual_unread>=0)
);
INSERT INTO notification_projection_state
SELECT 1,(SELECT COUNT(*) FROM notifications),(SELECT COUNT(*) FROM notification_attention),
    (SELECT COUNT(*) FROM notification_attention WHERE dismissed_event_sequence IS NULL),
    (SELECT COUNT(*) FROM notification_attention
        WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL);

ALTER TABLE notification_attention ADD COLUMN published_event_sequence BIGINT;
UPDATE notification_attention a SET published_event_sequence=n.published_event_sequence
FROM notifications n WHERE n.notification_id=a.notification_id;
ALTER TABLE notification_attention ALTER COLUMN published_event_sequence SET NOT NULL;
ALTER TABLE notification_attention ADD COLUMN inbox_state SMALLINT
    GENERATED ALWAYS AS ((dismissed_event_sequence IS NULL)::int) STORED;
ALTER TABLE notification_attention ADD COLUMN unread_state SMALLINT
    GENERATED ALWAYS AS ((read_event_sequence IS NULL AND dismissed_event_sequence IS NULL)::int) STORED;
CREATE INDEX notification_inbox_order ON notification_attention(inbox_state,published_event_sequence DESC);
CREATE INDEX notification_unread_order ON notification_attention(unread_state,published_event_sequence DESC);
CREATE INDEX notification_history_order ON notification_attention(published_event_sequence DESC);

CREATE FUNCTION maintain_notification_projection_state() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE notices bigint := 0; attention bigint := 0; inbox bigint := 0; unread bigint := 0;
        present boolean; affected bigint;
BEGIN
    IF TG_TABLE_NAME='notifications' THEN
        IF TG_OP='INSERT' THEN notices := 1;
        ELSIF TG_OP='DELETE' THEN notices := -1;
        ELSE
            EXECUTE pg_catalog.format(
                'SELECT EXISTS(SELECT 1 FROM %I.notification_attention WHERE notification_id=$1 AND (notification_id<>$2 OR published_event_sequence<>$3))',
                TG_TABLE_SCHEMA) INTO present USING OLD.notification_id,NEW.notification_id,NEW.published_event_sequence;
            IF present THEN RAISE EXCEPTION 'notification publication order differs from its source'; END IF;
        END IF;
    ELSIF TG_TABLE_NAME='notification_attention' THEN
        IF TG_OP<>'DELETE' THEN
            EXECUTE pg_catalog.format(
                'SELECT EXISTS(SELECT 1 FROM %I.notifications WHERE notification_id=$1 AND published_event_sequence=$2)',
                TG_TABLE_SCHEMA) INTO present USING NEW.notification_id,NEW.published_event_sequence;
            IF NOT present THEN RAISE EXCEPTION 'notification publication order differs from its source'; END IF;
        END IF;
        IF TG_OP='INSERT' THEN
            attention := 1; inbox := NEW.inbox_state; unread := NEW.unread_state;
        ELSIF TG_OP='DELETE' THEN
            attention := -1; inbox := -OLD.inbox_state; unread := -OLD.unread_state;
        ELSE
            inbox := NEW.inbox_state-OLD.inbox_state; unread := NEW.unread_state-OLD.unread_state;
        END IF;
    ELSE RAISE EXCEPTION 'notification physical state source differs';
    END IF;
    EXECUTE pg_catalog.format(
        'UPDATE %I.notification_projection_state SET actual_notices=actual_notices+$1,actual_attention=actual_attention+$2,actual_inbox=actual_inbox+$3,actual_unread=actual_unread+$4 WHERE singleton=1',
        TG_TABLE_SCHEMA) USING notices,attention,inbox,unread;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'notification physical state is unavailable'; END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION maintain_notification_projection_state() FROM PUBLIC;
CREATE TRIGGER notification_state_notice_change AFTER INSERT OR UPDATE OR DELETE ON notifications
FOR EACH ROW EXECUTE FUNCTION maintain_notification_projection_state();
CREATE TRIGGER notification_state_attention_change AFTER INSERT OR UPDATE OR DELETE ON notification_attention
FOR EACH ROW EXECUTE FUNCTION maintain_notification_projection_state();
