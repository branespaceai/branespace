-- Write using the actual sequence assigned to the preceding canonical event.
CREATE VIEW personal_turn_acceptances (event_id,event_type,actor_id,source,payload,projection)
AS SELECT NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_personal_turn_acceptance INSTEAD OF INSERT ON personal_turn_acceptances
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
        VALUES (NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload);
    INSERT INTO conversation_agent_turns (
        turn_id, conversation_id, submitted_message_id, submitted_content_object_id, preset_id, preset_revision,
        preset_display_name, agent_provider_id, agent_provider_plugin_id, model_provider_id,
        model_provider_plugin_id, model_id, conversation_authority_agent_provider_id,
        conversation_authority_agent_provider_plugin_id, execution_profile, command_origin, reason_code, reason,
        created_at, updated_at, history_transition_id, state, revision, accepted_event_id,
        accepted_event_sequence, latest_event_id, latest_event_sequence
    ) SELECT
        NEW.projection ->> '$.turn_id',
        NEW.projection ->> '$.conversation_id',
        NEW.projection ->> '$.submitted_message_id',
        NEW.projection ->> '$.submitted_content_object_id',
        NEW.projection ->> '$.preset_id',
        NEW.projection ->> '$.preset_revision',
        NEW.projection ->> '$.preset_display_name',
        NEW.projection ->> '$.agent_provider_id',
        NEW.projection ->> '$.agent_provider_plugin_id',
        NEW.projection ->> '$.model_provider_id',
        NEW.projection ->> '$.model_provider_plugin_id',
        NEW.projection ->> '$.model_id',
        NEW.projection ->> '$.conversation_authority_agent_provider_id',
        NEW.projection ->> '$.conversation_authority_agent_provider_plugin_id',
        NEW.projection ->> '$.execution_profile',
        NEW.projection ->> '$.command_origin',
        NEW.projection ->> '$.reason_code',
        NEW.projection ->> '$.reason',
        NEW.projection ->> '$.created_at',
        NEW.projection ->> '$.updated_at',
        NULL,
        'queued',
        1,
        e.id,
        e.sequence,
        e.id,
        e.sequence
    FROM events e WHERE e.id=NEW.event_id;
END;
