CREATE PROCEDURE core_accept_presented_turn(IN eid VARCHAR(36), IN kind VARCHAR(255), IN actor VARCHAR(255),
    IN event_source VARCHAR(255), IN envelope JSON, IN projection JSON, IN history_key VARCHAR(36))
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (eid,kind,actor,event_source,envelope);
    INSERT INTO conversation_agent_turns (
        turn_id, conversation_id, submitted_message_id, submitted_content_object_id, preset_id, preset_revision,
        preset_display_name, agent_provider_id, agent_provider_plugin_id, model_provider_id,
        model_provider_plugin_id, model_id, conversation_authority_agent_provider_id,
        conversation_authority_agent_provider_plugin_id, execution_profile, command_origin, reason_code, reason,
        created_at, updated_at, web_presenter_session_id, history_id, state, revision, accepted_event_id, accepted_event_sequence,
        latest_event_id, latest_event_sequence
    ) SELECT
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.turn_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.conversation_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.submitted_message_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.submitted_content_object_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.preset_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.preset_revision')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.preset_display_name')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.agent_provider_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.agent_provider_plugin_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.model_provider_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.model_provider_plugin_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.model_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.conversation_authority_agent_provider_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.conversation_authority_agent_provider_plugin_id')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.execution_profile')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.command_origin')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.reason_code')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.reason')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.created_at')),
        JSON_UNQUOTE(JSON_EXTRACT(projection,'$.updated_at')),
        JSON_VALUE(projection,'$.web_presenter_session_id' RETURNING CHAR(36) NULL ON EMPTY ERROR ON ERROR),
        history_key,
        'queued',
        1,
        e.id,
        e.sequence,
        e.id,
        e.sequence
    FROM events e WHERE e.id=eid;
END
/
