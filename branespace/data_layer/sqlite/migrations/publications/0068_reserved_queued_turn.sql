CREATE VIEW reserved_queued_turn_messages (
    facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body,
    event_id,event_type,actor_id,source,payload,projection,previous_event,previous_state,
    input_event,input_payload,input_link,reservation
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_reserved_queued_turn INSTEAD OF INSERT ON reserved_queued_turn_messages
BEGIN
    INSERT INTO queued_turn_messages VALUES (
        NEW.facts,NEW.nodes,NEW.links,NEW.owners,NEW.brane_id,
        NEW.object_id,NEW.schema_id,NEW.size_bytes,NEW.body,NEW.event_id,
        NEW.event_type,NEW.actor_id,NEW.source,NEW.payload,NEW.projection,
        NEW.previous_event,NEW.previous_state,NEW.input_event,NEW.input_payload,NEW.input_link
    );
    UPDATE command_idempotency
    SET state='completed',invocation_id=json_extract(NEW.projection,'$.turn_id'),trace_event_id=NEW.event_id,
        trace_event_sequence=(SELECT sequence FROM events WHERE id=NEW.event_id)
    WHERE command_name IS json_extract(NEW.reservation,'$.command_name')
      AND command_origin IS json_extract(NEW.reservation,'$.command_origin')
      AND authority_scope IS json_extract(NEW.reservation,'$.authority_scope')
      AND profile_namespace IS json_extract(NEW.reservation,'$.profile_namespace')
      AND caller_plugin_id IS json_extract(NEW.reservation,'$.caller_plugin_id')
      AND capability_name IS json_extract(NEW.reservation,'$.capability_name')
      AND requested_provider_id IS json_extract(NEW.reservation,'$.requested_provider_id')
      AND idempotency_key IS json_extract(NEW.reservation,'$.idempotency_key')
      AND request_digest IS json_extract(NEW.reservation,'$.request_digest')
      AND state IS json_extract(NEW.reservation,'$.state')
      AND selected_provider_id IS json_extract(NEW.reservation,'$.selected_provider_id')
      AND invocation_id IS json_extract(NEW.reservation,'$.invocation_id')
      AND trace_event_id IS json_extract(NEW.reservation,'$.trace_event_id')
      AND trace_event_sequence IS json_extract(NEW.reservation,'$.trace_event_sequence')
      AND failure_category IS json_extract(NEW.reservation,'$.failure_category')
      AND failure_reason IS json_extract(NEW.reservation,'$.failure_reason')
      AND created_at IS json_extract(NEW.reservation,'$.created_at')
      AND updated_at IS json_extract(NEW.reservation,'$.updated_at')
      AND expires_at IS json_extract(NEW.reservation,'$.expires_at');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Queued reservation changed') END;
END;
