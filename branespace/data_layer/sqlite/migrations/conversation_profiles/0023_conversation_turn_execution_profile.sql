ALTER TABLE conversation_agent_turns
ADD COLUMN execution_profile TEXT NOT NULL
DEFAULT 'agent.run.single_move.model_only.v1'
CHECK (execution_profile IN (
    'agent.run.single_move.model_only.v1',
    'agent.run.single_move.contextual.v1',
    'agent.run.single_move.conversation_history.model_only.v1',
    'agent.run.single_move.conversation_history.contextual.v1'
));

UPDATE conversation_agent_turns
SET execution_profile = 'agent.run.single_move.contextual.v1'
WHERE EXISTS (
    SELECT 1
    FROM conversation_agent_turn_attachments AS attachment
    WHERE attachment.turn_id = conversation_agent_turns.turn_id
);

CREATE TRIGGER conversation_agent_turns_execution_profile_immutable
BEFORE UPDATE OF execution_profile ON conversation_agent_turns
WHEN NEW.execution_profile <> OLD.execution_profile
BEGIN
    SELECT RAISE(ABORT, 'conversation turn execution profile is immutable');
END;
