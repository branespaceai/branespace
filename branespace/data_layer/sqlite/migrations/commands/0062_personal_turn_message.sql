CREATE VIEW personal_turn_message_publications (
    facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body,
    event_id,event_type,actor_id,source,payload,projection,previous_event,previous_state
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_personal_turn_message INSTEAD OF INSERT ON personal_turn_message_publications
BEGIN
    INSERT INTO message_graph_publications VALUES
        (NEW.facts,NEW.nodes,NEW.links,NEW.owners,NEW.brane_id,NEW.object_id,NEW.schema_id,NEW.size_bytes,NEW.body);
    INSERT INTO personal_turn_acceptances
        SELECT NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload,NEW.projection
        WHERE NEW.previous_event IS NULL;
    INSERT INTO personal_turn_transitions
        SELECT NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload,NEW.previous_event,
               NEW.previous_state,NEW.projection WHERE NEW.previous_event IS NOT NULL;
END;
