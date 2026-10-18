-- A routing reservation belongs to the history that contains its first fact.
ALTER TABLE conversation_routing_attempts
    ADD COLUMN history_transition_id TEXT REFERENCES events(id);
UPDATE conversation_routing_attempts SET history_transition_id = (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < (SELECT e.sequence FROM branes b JOIN events e
          ON e.id = b.source_event_id WHERE b.id = conversation_routing_attempts.attempt_id)
    ORDER BY h.sequence DESC LIMIT 1
);
DROP INDEX conversation_routing_active;
CREATE UNIQUE INDEX conversation_routing_active
    ON conversation_routing_attempts(conversation_id, COALESCE(history_transition_id, 'initial'))
    WHERE state IN ('reserved', 'classifying', 'selected', 'dispatching');

CREATE TRIGGER conversation_routing_history_insert BEFORE INSERT ON conversation_routing_attempts
WHEN NOT EXISTS (
    SELECT 1 FROM branes b JOIN events a ON a.id = b.source_event_id
    WHERE b.id = NEW.attempt_id AND b.brane_type = 'core.conversation.routing_attempt.v1'
      AND a.id = NEW.latest_event_id
      AND a.event_type = 'kernel.profile_routing.attempt.updated'
      AND a.source = 'kernel.profile_routing'
      AND json_extract(a.payload_json, '$.attempt_id') = NEW.attempt_id
      AND json_extract(a.payload_json, '$.session_id') = NEW.conversation_id
      AND json_extract(a.payload_json, '$.revision') = 1 AND NEW.revision = 1
      AND json_extract(a.payload_json, '$.state') = 'reserved' AND NEW.state = 'reserved'
) OR NEW.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
      AND h.sequence < (SELECT a.sequence FROM events a WHERE a.id = NEW.latest_event_id)
    ORDER BY h.sequence DESC LIMIT 1
)
BEGIN
    SELECT RAISE(ABORT, 'Routing history must match canonical reservation');
END;

CREATE TRIGGER conversation_routing_history_update BEFORE UPDATE ON conversation_routing_attempts
WHEN NEW.history_transition_id IS NOT OLD.history_transition_id
  OR OLD.history_transition_id IS NOT (
    SELECT h.id FROM events h WHERE h.event_type = 'kernel.storage.history_transitioned.v1'
    ORDER BY h.sequence DESC LIMIT 1
  )
BEGIN
    SELECT RAISE(ABORT, 'Historical routing cannot gain current mutation authority');
END;
