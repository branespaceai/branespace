-- Publish the three derived inbox rows in the event writer's transaction.
CREATE VIEW notification_publications (
    notification_id,source_kind,source_id,source_key,source_scope,release_id,
    title,body,severity,evidence_json,published_event_sequence,recipient
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_notification_publication INSTEAD OF INSERT ON notification_publications
BEGIN
    INSERT INTO notifications (
        notification_id,source_kind,source_id,source_key,source_scope,release_id,
        title,body,severity,evidence_json,published_event_sequence
    ) VALUES (NEW.notification_id,NEW.source_kind,NEW.source_id,NEW.source_key,NEW.source_scope,
              NEW.release_id,NEW.title,NEW.body,NEW.severity,NEW.evidence_json,NEW.published_event_sequence);
    INSERT INTO notification_attention (
        notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence
    ) VALUES (NEW.notification_id,NEW.recipient,1,NEW.published_event_sequence,NEW.published_event_sequence);
    UPDATE notification_projection SET event_sequence=NEW.published_event_sequence,
        notice_count=notice_count+1,inbox_count=inbox_count+1,unread_count=unread_count+1
        WHERE singleton=1 AND event_sequence<NEW.published_event_sequence;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'notification projection changed') END;
END;
