CREATE VIEW pending_input_publications (facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body)
AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_pending_input INSTEAD OF INSERT ON pending_input_publications
BEGIN
    INSERT INTO message_graph_publications VALUES
        (NEW.facts,NEW.nodes,NEW.links,NEW.owners,NEW.brane_id,NEW.object_id,NEW.schema_id,NEW.size_bytes,NEW.body);
    INSERT INTO conversation_pending_inputs
        (input_id,session_id,mode,revision,state,position,command_object_id,request_digest,target_turn_id,turn_id,reason,latest_event_id)
    SELECT json_extract(payload_json,'$.input_id'),json_extract(payload_json,'$.session_id'),json_extract(payload_json,'$.mode'),
           json_extract(payload_json,'$.revision'),json_extract(payload_json,'$.state'),json_extract(payload_json,'$.position'),
           json_extract(payload_json,'$.command_object_id'),json_extract(payload_json,'$.request_digest'),
           json_extract(payload_json,'$.target_turn_id'),json_extract(payload_json,'$.turn_id'),json_extract(payload_json,'$.reason'),id
    FROM events WHERE id=json_extract(NEW.facts,'$[0][0]');
END;
