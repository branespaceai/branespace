CREATE PROCEDURE core_write_routing_attempt(IN facts JSON, IN nodes JSON, IN links JSON,
    IN route_id VARCHAR(36), IN route_conversation VARCHAR(36), IN route_digest VARCHAR(71),
    IN route_state VARCHAR(32), IN route_revision BIGINT, IN route_turn VARCHAR(36),
    IN route_event VARCHAR(36), IN route_payload LONGTEXT, IN route_before BIGINT, IN route_prior_state VARCHAR(32))
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_write_ordered_graph(facts,nodes,links,JSON_ARRAY());
    IF route_before IS NULL THEN
        INSERT INTO conversation_routing_attempts (
            attempt_id,conversation_id,request_key_digest,state,revision,turn_id,latest_event_id,payload_json
        ) VALUES (route_id,route_conversation,route_digest,route_state,route_revision,route_turn,route_event,route_payload);
    ELSE
        UPDATE conversation_routing_attempts SET state=route_state,revision=route_revision,turn_id=route_turn,
            latest_event_id=route_event,payload_json=route_payload
            WHERE attempt_id=route_id AND revision=route_before AND state=route_prior_state;
        IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Routing attempt changed'; END IF;
    END IF;
END
/
