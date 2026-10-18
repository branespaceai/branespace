-- History is a projection of canonical acceptance, never new dispatch authority.
ALTER TABLE conversation_agent_turns ADD COLUMN history_transition_id TEXT REFERENCES events(id);
UPDATE conversation_agent_turns SET history_transition_id = (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < conversation_agent_turns.accepted_event_sequence
    ORDER BY h.sequence DESC LIMIT 1
);
DROP INDEX conversation_agent_turns_one_active_per_conversation;
CREATE UNIQUE INDEX conversation_agent_turns_one_active_per_conversation
    ON conversation_agent_turns(conversation_id, COALESCE(history_transition_id, 'initial'))
    WHERE state IN ('queued', 'running', 'cancellation_requested');
CREATE INDEX conversation_turn_history_sequence
    ON conversation_agent_turns(history_transition_id, accepted_event_sequence);

CREATE TRIGGER conversation_turn_history_insert BEFORE INSERT ON conversation_agent_turns
WHEN NOT EXISTS (
    SELECT 1 FROM events a WHERE a.id = NEW.accepted_event_id
      AND a.sequence = NEW.accepted_event_sequence
      AND a.event_type = 'kernel.conversation.turn.accepted'
      AND a.source = 'kernel.conversation.runtime'
      AND json_extract(a.payload_json, '$.turn_id') = NEW.turn_id
      AND json_extract(a.payload_json, '$.conversation_id') = NEW.conversation_id
) OR NEW.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < NEW.accepted_event_sequence ORDER BY h.sequence DESC LIMIT 1
)
BEGIN
    SELECT RAISE(ABORT, 'Turn history must match canonical acceptance');
END;

CREATE TRIGGER conversation_turn_history_update BEFORE UPDATE ON conversation_agent_turns
WHEN NEW.history_transition_id IS NOT OLD.history_transition_id
  OR OLD.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
    ORDER BY h.sequence DESC LIMIT 1
  )
BEGIN
    SELECT RAISE(ABORT, 'Historical turns cannot gain current mutation authority');
END;
