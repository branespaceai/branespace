CREATE VIEW queued_turn_answers (
    facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body,
    event_id,event_type,actor_id,source,payload,projection,previous_event,previous_state,
    input_event,input_payload
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_queued_turn_answer INSTEAD OF INSERT ON queued_turn_answers
BEGIN
    INSERT INTO personal_turn_message_publications VALUES (
        NEW.facts,NEW.nodes,NEW.links,NEW.owners,NEW.brane_id,NEW.object_id,NEW.schema_id,NEW.size_bytes,
        NEW.body,NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload,NEW.projection,
        NEW.previous_event,NEW.previous_state
    );
    INSERT INTO pending_input_transitions VALUES (NEW.input_event,'running',NEW.input_payload);
END;
