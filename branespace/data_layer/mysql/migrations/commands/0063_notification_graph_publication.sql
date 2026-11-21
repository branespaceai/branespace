CREATE PROCEDURE core_publish_notification_graph(
    IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON, IN eid VARCHAR(36),
    IN notice_id VARCHAR(128), IN kind VARCHAR(32), IN source_name LONGTEXT, IN source_key_value LONGTEXT,
    IN scope_value LONGTEXT, IN release_value LONGTEXT, IN title_value LONGTEXT, IN body_value LONGTEXT,
    IN severity_value VARCHAR(32), IN evidence LONGTEXT, IN recipient VARCHAR(128))
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    DECLARE event_seq BIGINT;
    CALL core_write_ordered_graph(facts,nodes,links,owners);
    SELECT sequence INTO event_seq FROM events WHERE id=eid;
    CALL core_publish_notification(notice_id,kind,source_name,source_key_value,scope_value,release_value,
                                   title_value,body_value,severity_value,evidence,event_seq,recipient);
END
/
