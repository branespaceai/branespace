CREATE PROCEDURE core_publish_reserved_queued_turn(
    IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON, IN message_key VARCHAR(512),
    IN body_key VARCHAR(64), IN body_schema VARCHAR(512), IN body_size BIGINT, IN body_text LONGTEXT,
    IN eid VARCHAR(36), IN kind VARCHAR(255), IN actor VARCHAR(255), IN event_source VARCHAR(255),
    IN envelope JSON, IN projection JSON, IN old_event VARCHAR(36), IN old_state VARCHAR(32),
    IN history_key VARCHAR(36), IN input_event VARCHAR(36), IN input_payload JSON, IN input_link JSON,
    IN reservation_doc JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_publish_queued_turn_message(facts,nodes,links,owners,message_key,body_key,body_schema,body_size,
        body_text,eid,kind,actor,event_source,envelope,projection,old_event,old_state,history_key,
        input_event,input_payload,input_link);
    UPDATE command_idempotency
    SET state='completed',invocation_id=JSON_UNQUOTE(JSON_EXTRACT(projection,'$.turn_id')),trace_event_id=eid,
        trace_event_sequence=(SELECT sequence FROM events WHERE id=eid)
    WHERE storage_key=UNHEX(JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.storage_key')))
      AND command_name=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.command_name'))
      AND command_origin=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.command_origin'))
      AND authority_scope=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.authority_scope'))
      AND profile_namespace <=> CASE WHEN JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.profile_namespace'))='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.profile_namespace')) END
      AND caller_plugin_id <=> CASE WHEN JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.caller_plugin_id'))='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.caller_plugin_id')) END
      AND capability_name <=> CASE WHEN JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.capability_name'))='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.capability_name')) END
      AND requested_provider_id <=> CASE WHEN JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.requested_provider_id'))='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.requested_provider_id')) END
      AND idempotency_key=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.idempotency_key'))
      AND request_digest=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.request_digest'))
      AND state=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.state'))
      AND selected_provider_id=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.selected_provider_id'))
      AND invocation_id IS NULL
      AND trace_event_id IS NULL
      AND trace_event_sequence IS NULL
      AND failure_category IS NULL
      AND failure_reason IS NULL
      AND created_at=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.created_at'))
      AND updated_at=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.updated_at'))
      AND expires_at=JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.expires_at'));
    IF ROW_COUNT()<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Queued reservation changed';
    END IF;
END
/
