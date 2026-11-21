CREATE VIEW queued_turn_messages (
    facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body,
    event_id,event_type,actor_id,source,payload,projection,previous_event,previous_state,
    input_event,input_payload,input_link
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_queued_turn_message INSTEAD OF INSERT ON queued_turn_messages
BEGIN
    INSERT INTO personal_turn_message_publications VALUES (
        NEW.facts,NEW.nodes,NEW.links,NEW.owners,NEW.brane_id,NEW.object_id,NEW.schema_id,NEW.size_bytes,
        NEW.body,NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload,NEW.projection,NULL,NULL
    );
    INSERT INTO pending_input_handoffs VALUES (NEW.input_event,'dispatching',NEW.input_payload,NEW.input_link);
END;
