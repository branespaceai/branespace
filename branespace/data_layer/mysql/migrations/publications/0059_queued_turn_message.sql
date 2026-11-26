CREATE PROCEDURE core_publish_queued_turn_message(
    IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON, IN message_key VARCHAR(512),
    IN body_key VARCHAR(64), IN body_schema VARCHAR(512), IN body_size BIGINT, IN body_text LONGTEXT,
    IN eid VARCHAR(36), IN kind VARCHAR(255), IN actor VARCHAR(255), IN event_source VARCHAR(255),
    IN envelope JSON, IN projection JSON, IN old_event VARCHAR(36), IN old_state VARCHAR(32),
    IN history_key VARCHAR(36), IN input_event VARCHAR(36), IN input_payload JSON, IN input_link JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_publish_turn_message(facts,nodes,links,owners,message_key,body_key,body_schema,body_size,body_text,
                                  eid,kind,actor,event_source,envelope,projection,NULL,NULL,history_key);
    CALL core_link_personal_input(input_event,'dispatching',input_payload,input_link);
END
/
