CREATE PROCEDURE core_publish_notification(
    IN notice_id VARCHAR(128), IN kind VARCHAR(32), IN source_name LONGTEXT, IN source_key_value LONGTEXT,
    IN scope_value LONGTEXT, IN release_value LONGTEXT, IN title_value LONGTEXT, IN body_value LONGTEXT,
    IN severity_value VARCHAR(32), IN evidence LONGTEXT, IN event_seq BIGINT, IN recipient VARCHAR(128))
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    INSERT INTO notifications (
        notification_id,source_kind,source_id,source_key,source_scope,release_id,
        title,body,severity,evidence_json,published_event_sequence
    ) VALUES (notice_id,kind,source_name,source_key_value,scope_value,release_value,
              title_value,body_value,severity_value,evidence,event_seq);
    INSERT INTO notification_attention (
        notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence
    ) VALUES (notice_id,recipient,1,event_seq,event_seq);
    UPDATE notification_projection SET event_sequence=event_seq,
        notice_count=notice_count+1,inbox_count=inbox_count+1,unread_count=unread_count+1
        WHERE singleton=1 AND event_sequence<event_seq;
    IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='notification projection changed'; END IF;
END
/
