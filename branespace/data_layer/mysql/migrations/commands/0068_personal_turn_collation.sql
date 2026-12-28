DROP PROCEDURE core_transition_personal_turn
/
CREATE PROCEDURE core_transition_personal_turn(IN eid VARCHAR(36), IN kind VARCHAR(255), IN actor VARCHAR(255),
    IN event_source VARCHAR(255), IN envelope JSON, IN old_event VARCHAR(36), IN old_state VARCHAR(32),
    IN target_projection JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (eid,kind,actor,event_source,envelope);
    UPDATE conversation_agent_turns SET revision=revision+1,latest_event_id=eid,
        latest_event_sequence=(SELECT sequence FROM events WHERE id=eid),
        state=NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.state')) COLLATE utf8mb4_0900_bin,'null'),
        updated_at=NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.updated_at')) COLLATE utf8mb4_0900_bin,'null'),
        reason_code=NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.reason_code')) COLLATE utf8mb4_0900_bin,'null'),
        reason=NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.reason')) COLLATE utf8mb4_0900_bin,'null'),
        started_at=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.started_at') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.started_at')) COLLATE utf8mb4_0900_bin,'null') ELSE started_at END,
        claimed_generation_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.claimed_generation_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.claimed_generation_id')) COLLATE utf8mb4_0900_bin,'null') ELSE claimed_generation_id END,
        terminal_at=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.terminal_at') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.terminal_at')) COLLATE utf8mb4_0900_bin,'null') ELSE terminal_at END,
        agent_run_invocation_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.agent_run_invocation_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.agent_run_invocation_id')) COLLATE utf8mb4_0900_bin,'null') ELSE agent_run_invocation_id END,
        job_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.job_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.job_id')) COLLATE utf8mb4_0900_bin,'null') ELSE job_id END,
        run_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.run_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.run_id')) COLLATE utf8mb4_0900_bin,'null') ELSE run_id END,
        move_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.move_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.move_id')) COLLATE utf8mb4_0900_bin,'null') ELSE move_id END,
        output_message_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.output_message_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.output_message_id')) COLLATE utf8mb4_0900_bin,'null') ELSE output_message_id END,
        output_content_object_id=CASE WHEN JSON_CONTAINS_PATH(target_projection,'one','$.output_content_object_id') THEN NULLIF(JSON_UNQUOTE(JSON_EXTRACT(target_projection,'$.output_content_object_id')) COLLATE utf8mb4_0900_bin,'null') ELSE output_content_object_id END
    WHERE turn_id=JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.turn_id'))
        AND revision=CAST(JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.previous_revision')) AS SIGNED)
        AND state=old_state AND latest_event_id=old_event;
    SELECT ROW_COUNT() AS affected;
END
/
DROP PROCEDURE core_publish_reserved_queued_turn
/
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
      AND profile_namespace <=> CASE WHEN (JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.profile_namespace')) COLLATE utf8mb4_0900_bin)='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.profile_namespace')) END
      AND caller_plugin_id <=> CASE WHEN (JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.caller_plugin_id')) END
      AND capability_name <=> CASE WHEN (JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.capability_name')) COLLATE utf8mb4_0900_bin)='NULL' THEN NULL
          ELSE JSON_UNQUOTE(JSON_EXTRACT(reservation_doc,'$.capability_name')) END
      AND requested_provider_id <=> CASE WHEN (JSON_TYPE(JSON_EXTRACT(reservation_doc,'$.requested_provider_id')) COLLATE utf8mb4_0900_bin)='NULL' THEN NULL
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
