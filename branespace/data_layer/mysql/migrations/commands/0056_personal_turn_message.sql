CREATE PROCEDURE core_publish_turn_message(
    IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON, IN message_key VARCHAR(512),
    IN body_key VARCHAR(64), IN body_schema VARCHAR(512), IN body_size BIGINT, IN body_text LONGTEXT,
    IN eid VARCHAR(36), IN kind VARCHAR(255), IN actor VARCHAR(255), IN event_source VARCHAR(255),
    IN envelope JSON, IN projection JSON, IN old_event VARCHAR(36), IN old_state VARCHAR(32), IN history_key VARCHAR(36))
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_publish_message_graph(facts,nodes,links,owners,message_key,body_key,body_schema,body_size,body_text);
    IF old_event IS NULL THEN
        CALL core_accept_presented_turn(eid,kind,actor,event_source,envelope,projection,history_key);
    ELSE
        CALL core_transition_personal_turn(eid,kind,actor,event_source,envelope,old_event,old_state,projection);
    END IF;
END
/
