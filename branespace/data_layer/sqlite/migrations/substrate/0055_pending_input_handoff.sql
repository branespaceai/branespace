-- Link the accepted turn and its input revision under the same native compare-and-set.
CREATE VIEW pending_input_handoffs (event_id,previous_state,payload,link) AS SELECT NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_pending_input_handoff INSTEAD OF INSERT ON pending_input_handoffs
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    VALUES (NEW.event_id,'kernel.conversation_inputs.updated','local.node.operator','kernel.conversation_inputs',NEW.payload);
    UPDATE conversation_pending_inputs SET revision=revision+1, state=NEW.payload ->> '$.state',
        reason=NEW.payload ->> '$.reason', turn_id=NEW.payload ->> '$.turn_id', latest_event_id=NEW.event_id
    WHERE input_id=NEW.payload ->> '$.input_id' AND revision=(NEW.payload ->> '$.revision')-1
        AND state=NEW.previous_state AND turn_id IS NULL;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'personal input changed') END;
    INSERT INTO relation_projection_batches(entries) VALUES (NEW.link);
END;
