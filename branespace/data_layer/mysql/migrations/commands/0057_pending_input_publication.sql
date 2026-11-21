CREATE PROCEDURE core_publish_pending_input(
    IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON, IN input_key VARCHAR(512),
    IN body_key VARCHAR(64), IN body_schema VARCHAR(512), IN body_size BIGINT, IN body_text LONGTEXT)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_publish_message_graph(facts,nodes,links,owners,input_key,body_key,body_schema,body_size,body_text);
    INSERT INTO conversation_pending_inputs
        (input_id,session_id,mode,revision,state,position,command_object_id,request_digest,target_turn_id,turn_id,reason,latest_event_id)
    SELECT p.input_id,p.session_id,p.input_mode,p.revision,p.input_state,p.pos,p.command_object_id,p.request_digest,
           p.target_turn_id,p.turn_id,p.reason,e.id
    FROM events e JOIN JSON_TABLE(e.payload_json,'$' COLUMNS (
        input_id VARCHAR(512) PATH '$.input_id', session_id VARCHAR(512) PATH '$.session_id',
        input_mode VARCHAR(16) PATH '$.mode', revision BIGINT PATH '$.revision', input_state VARCHAR(32) PATH '$.state',
        pos BIGINT PATH '$.position', command_object_id VARCHAR(64) PATH '$.command_object_id',
        request_digest VARCHAR(128) PATH '$.request_digest', target_turn_id VARCHAR(512) PATH '$.target_turn_id',
        turn_id VARCHAR(512) PATH '$.turn_id', reason TEXT PATH '$.reason'
    )) AS p ON TRUE
    WHERE e.id=JSON_UNQUOTE(JSON_EXTRACT(facts,'$[0][0]'));
END
/
