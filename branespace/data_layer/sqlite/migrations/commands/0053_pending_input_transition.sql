-- A non-storing command view for an existing personal input whose links stay fixed.
CREATE VIEW pending_input_transitions (event_id, previous_state, payload) AS SELECT NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_pending_input_transition INSTEAD OF INSERT ON pending_input_transitions
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    VALUES (NEW.event_id,'kernel.conversation_inputs.updated','local.node.operator','kernel.conversation_inputs',NEW.payload);
    UPDATE conversation_pending_inputs SET revision=revision+1, state=NEW.payload ->> '$.state',
        reason=NEW.payload ->> '$.reason', latest_event_id=NEW.event_id
    WHERE input_id=NEW.payload ->> '$.input_id' AND revision=(NEW.payload ->> '$.revision')-1 AND state=NEW.previous_state;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'personal input changed') END;
END;
