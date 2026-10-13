-- Retain historical work verbatim while separating current admission cohorts.
ALTER TABLE conversation_agent_turns ADD COLUMN history_id TEXT COLLATE "C";
UPDATE conversation_agent_turns t SET history_id = (
    SELECT CASE WHEN e.payload_json::jsonb ? 'managed'
        THEN e.payload_json::jsonb->'managed'->>'history_id'
        ELSE (SELECT history_id FROM core_storage_identity WHERE singleton = 1) END
    FROM events e WHERE e.id = t.accepted_event_id AND e.sequence = t.accepted_event_sequence
      AND e.event_type = 'kernel.conversation.turn.accepted'
      AND e.source = 'kernel.conversation.runtime'
      AND (e.payload_json::jsonb->>'turn_id') COLLATE "C" = t.turn_id
      AND (e.payload_json::jsonb->>'conversation_id') COLLATE "C" = t.conversation_id
);
ALTER TABLE conversation_agent_turns ALTER COLUMN history_id SET NOT NULL;
ALTER TABLE conversation_agent_turns ADD CHECK (
    history_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
);
DROP INDEX conversation_turn_one_active_idx;
CREATE UNIQUE INDEX conversation_turn_one_active_idx
    ON conversation_agent_turns(conversation_id, history_id)
    WHERE state IN ('queued','running','cancellation_requested');
CREATE INDEX conversation_turn_cohort_sequence
    ON conversation_agent_turns(conversation_id, history_id, accepted_event_sequence);

CREATE FUNCTION validate_turn_history_cohort() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.history_id IS DISTINCT FROM OLD.history_id THEN
        RAISE EXCEPTION 'Turn history is immutable';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.accepted_event_id
          AND e.sequence = NEW.accepted_event_sequence
          AND e.event_type = 'kernel.conversation.turn.accepted'
          AND e.source = 'kernel.conversation.runtime'
          AND (e.payload_json::jsonb->>'turn_id') COLLATE "C" = NEW.turn_id
          AND (e.payload_json::jsonb->>'conversation_id') COLLATE "C" = NEW.conversation_id
          AND (CASE WHEN e.payload_json::jsonb ? 'managed'
              THEN e.payload_json::jsonb->'managed'->>'history_id'
              ELSE (SELECT history_id FROM core_storage_identity WHERE singleton = 1) END)
              COLLATE "C" = NEW.history_id
    ) THEN
        RAISE EXCEPTION 'Turn history requires its canonical acceptance';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER turn_history_cohort_guard BEFORE INSERT OR UPDATE ON conversation_agent_turns
    FOR EACH ROW EXECUTE FUNCTION validate_turn_history_cohort();

ALTER TABLE conversation_input_controls ADD COLUMN history_id TEXT COLLATE "C";
UPDATE conversation_input_controls SET history_id = (
    SELECT history_id FROM core_storage_identity WHERE singleton = 1
);
ALTER TABLE conversation_input_controls ALTER COLUMN history_id SET NOT NULL;
ALTER TABLE conversation_input_controls DROP CONSTRAINT conversation_input_controls_pkey;
ALTER TABLE conversation_input_controls ADD PRIMARY KEY (history_id, session_id);
CREATE INDEX managed_pending_control_history ON events
    (event_type, ((payload_json::jsonb->>'session_id') COLLATE "C"),
     ((payload_json::jsonb->>'history_id') COLLATE "C"), sequence);

CREATE FUNCTION validate_queue_control_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.history_id IS DISTINCT FROM OLD.history_id THEN
        RAISE EXCEPTION 'Queue control history is immutable';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.latest_event_id
          AND e.event_type = 'kernel.conversation_inputs.control.updated'
          AND e.source = 'kernel.conversation_inputs'
          AND (e.payload_json::jsonb->>'session_id') COLLATE "C" = NEW.session_id
          AND (e.payload_json::jsonb->>'history_id') COLLATE "C" = NEW.history_id
    ) THEN
        RAISE EXCEPTION 'Queue control history requires its canonical event';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER queue_control_history_guard BEFORE INSERT OR UPDATE ON conversation_input_controls
    FOR EACH ROW EXECUTE FUNCTION validate_queue_control_history();
