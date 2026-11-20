CREATE PROCEDURE core_advance_personal_input(IN eid VARCHAR(36), IN old_state VARCHAR(32), IN envelope LONGTEXT)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
        VALUES (eid,'kernel.conversation_inputs.updated','local.node.operator','kernel.conversation_inputs',envelope);
    UPDATE conversation_pending_inputs SET revision=revision+1,
        state=JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.state')),
        reason=CASE WHEN CAST(JSON_TYPE(JSON_EXTRACT(envelope,'$.reason')) AS BINARY)=_binary'NULL' THEN NULL
                    ELSE JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.reason')) END, latest_event_id=eid
        WHERE input_id=JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.input_id'))
        AND revision=CAST(JSON_UNQUOTE(JSON_EXTRACT(envelope,'$.revision')) AS SIGNED)-1 AND state=old_state;
    SELECT ROW_COUNT() AS affected;
END
/
