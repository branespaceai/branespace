-- An owned turn revision and its canonical event advance atomically.
CREATE VIEW personal_turn_transitions (event_id,event_type,actor_id,source,payload,previous_event,previous_state,projection)
AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_personal_turn_transition INSTEAD OF INSERT ON personal_turn_transitions
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
        VALUES (NEW.event_id,NEW.event_type,NEW.actor_id,NEW.source,NEW.payload);
    UPDATE conversation_agent_turns SET revision=revision+1, latest_event_id=NEW.event_id,
        latest_event_sequence=(SELECT sequence FROM events WHERE id=NEW.event_id),
        state=NEW.projection ->> '$.state',
        updated_at=NEW.projection ->> '$.updated_at',
        reason_code=NEW.projection ->> '$.reason_code',
        reason=NEW.projection ->> '$.reason',
        started_at=CASE WHEN json_type(NEW.projection,'$.started_at') IS NULL THEN started_at ELSE NEW.projection ->> '$.started_at' END,
        claimed_generation_id=CASE WHEN json_type(NEW.projection,'$.claimed_generation_id') IS NULL THEN claimed_generation_id ELSE NEW.projection ->> '$.claimed_generation_id' END,
        terminal_at=CASE WHEN json_type(NEW.projection,'$.terminal_at') IS NULL THEN terminal_at ELSE NEW.projection ->> '$.terminal_at' END,
        agent_run_invocation_id=CASE WHEN json_type(NEW.projection,'$.agent_run_invocation_id') IS NULL THEN agent_run_invocation_id ELSE NEW.projection ->> '$.agent_run_invocation_id' END,
        job_id=CASE WHEN json_type(NEW.projection,'$.job_id') IS NULL THEN job_id ELSE NEW.projection ->> '$.job_id' END,
        run_id=CASE WHEN json_type(NEW.projection,'$.run_id') IS NULL THEN run_id ELSE NEW.projection ->> '$.run_id' END,
        move_id=CASE WHEN json_type(NEW.projection,'$.move_id') IS NULL THEN move_id ELSE NEW.projection ->> '$.move_id' END,
        output_message_id=CASE WHEN json_type(NEW.projection,'$.output_message_id') IS NULL THEN output_message_id ELSE NEW.projection ->> '$.output_message_id' END,
        output_content_object_id=CASE WHEN json_type(NEW.projection,'$.output_content_object_id') IS NULL THEN output_content_object_id ELSE NEW.projection ->> '$.output_content_object_id' END
    WHERE turn_id=NEW.payload ->> '$.turn_id' AND revision=NEW.payload ->> '$.previous_revision'
        AND state=NEW.previous_state AND latest_event_id=NEW.previous_event;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'personal turn changed') END;
END;
