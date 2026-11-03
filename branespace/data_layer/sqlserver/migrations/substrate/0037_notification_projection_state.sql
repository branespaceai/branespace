-- Physical evidence remains independent of the app-owned completion marker.
CREATE TABLE notification_projection_state (
    singleton BIGINT NOT NULL PRIMARY KEY NONCLUSTERED CHECK(singleton=1),
    actual_notices BIGINT NOT NULL CHECK(actual_notices>=0),
    actual_attention BIGINT NOT NULL CHECK(actual_attention>=0),
    actual_inbox BIGINT NOT NULL CHECK(actual_inbox>=0),
    actual_unread BIGINT NOT NULL CHECK(actual_unread>=0)
)
/
INSERT INTO notification_projection_state
SELECT 1,(SELECT COUNT_BIG(*) FROM notifications),(SELECT COUNT_BIG(*) FROM notification_attention),
    (SELECT COUNT_BIG(*) FROM notification_attention WHERE dismissed_event_sequence IS NULL),
    (SELECT COUNT_BIG(*) FROM notification_attention
        WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL)
/
ALTER TABLE notification_attention ADD published_event_sequence BIGINT NULL
/
UPDATE a SET published_event_sequence=n.published_event_sequence
FROM notification_attention a JOIN notifications n ON n.notification_id=a.notification_id
/
ALTER TABLE notification_attention ALTER COLUMN published_event_sequence BIGINT NOT NULL
/
ALTER TABLE notification_attention ADD inbox_state AS
    (CASE WHEN dismissed_event_sequence IS NULL THEN 1 ELSE 0 END) PERSISTED
/
ALTER TABLE notification_attention ADD unread_state AS
    (CASE WHEN read_event_sequence IS NULL AND dismissed_event_sequence IS NULL THEN 1 ELSE 0 END) PERSISTED
/
CREATE INDEX notification_inbox_order ON notification_attention(inbox_state,published_event_sequence DESC) INCLUDE(notification_id)
/
CREATE INDEX notification_unread_order ON notification_attention(unread_state,published_event_sequence DESC) INCLUDE(notification_id)
/
CREATE INDEX notification_history_order ON notification_attention(published_event_sequence DESC) INCLUDE(notification_id)
/
CREATE TRIGGER notification_state_notice_change ON notifications AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    IF NOT EXISTS(SELECT 1 FROM inserted) AND NOT EXISTS(SELECT 1 FROM deleted) RETURN;
    IF EXISTS(SELECT 1 FROM inserted n JOIN notification_attention a
        ON a.notification_id=n.notification_id
        WHERE a.published_event_sequence<>n.published_event_sequence)
        THROW 50024,'notification publication order differs from its source',1;
    DECLARE @delta bigint=(SELECT COUNT_BIG(*) FROM inserted)-(SELECT COUNT_BIG(*) FROM deleted);
    UPDATE notification_projection_state SET actual_notices=actual_notices+@delta WHERE singleton=1;
    IF @@ROWCOUNT<>1 THROW 50024,'notification physical state is unavailable',1;
END
/
CREATE TRIGGER notification_state_attention_change ON notification_attention AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    IF NOT EXISTS(SELECT 1 FROM inserted) AND NOT EXISTS(SELECT 1 FROM deleted) RETURN;
    IF EXISTS(SELECT 1 FROM inserted a WHERE NOT EXISTS(SELECT 1 FROM notifications n
        WHERE n.notification_id=a.notification_id AND n.published_event_sequence=a.published_event_sequence))
        THROW 50024,'notification publication order differs from its source',1;
    DECLARE @attention bigint=(SELECT COUNT_BIG(*) FROM inserted)-(SELECT COUNT_BIG(*) FROM deleted);
    DECLARE @inbox bigint=(SELECT COALESCE(SUM(CONVERT(bigint,inbox_state)),0) FROM inserted)
        -(SELECT COALESCE(SUM(CONVERT(bigint,inbox_state)),0) FROM deleted);
    DECLARE @unread bigint=(SELECT COALESCE(SUM(CONVERT(bigint,unread_state)),0) FROM inserted)
        -(SELECT COALESCE(SUM(CONVERT(bigint,unread_state)),0) FROM deleted);
    UPDATE notification_projection_state SET actual_attention=actual_attention+@attention,
        actual_inbox=actual_inbox+@inbox,actual_unread=actual_unread+@unread WHERE singleton=1;
    IF @@ROWCOUNT<>1 THROW 50024,'notification physical state is unavailable',1;
END
/
CREATE OR ALTER TRIGGER core_changed_938611d72c916835 ON notification_projection_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
