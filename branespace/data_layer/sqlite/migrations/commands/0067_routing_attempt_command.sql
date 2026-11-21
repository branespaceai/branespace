CREATE VIEW routing_attempt_commands (
    facts,nodes,links,route_id,route_conversation,route_digest,route_state,route_revision,
    route_turn,route_event,route_payload,route_before,route_prior_state
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_routing_attempt INSTEAD OF INSERT ON routing_attempt_commands
BEGIN
    INSERT INTO ordered_graph_commands (facts,nodes,links,owners)
        VALUES (NEW.facts,NEW.nodes,NEW.links,'[]');
    INSERT INTO conversation_routing_attempts (
        attempt_id,conversation_id,request_key_digest,state,revision,turn_id,latest_event_id,
        payload_json,history_transition_id
    ) SELECT NEW.route_id,NEW.route_conversation,NEW.route_digest,NEW.route_state,NEW.route_revision,
        NEW.route_turn,NEW.route_event,NEW.route_payload,
        (SELECT id FROM events WHERE event_type='kernel.storage.history_transitioned.v1' ORDER BY sequence DESC LIMIT 1)
        WHERE NEW.route_before IS NULL;
    UPDATE conversation_routing_attempts SET state=NEW.route_state,revision=NEW.route_revision,
        turn_id=NEW.route_turn,latest_event_id=NEW.route_event,payload_json=NEW.route_payload
        WHERE attempt_id=NEW.route_id AND revision=NEW.route_before AND state=NEW.route_prior_state;
    SELECT CASE WHEN NEW.route_before IS NOT NULL AND changes()<>1 THEN RAISE(ABORT,'Routing attempt changed') END;
END;
