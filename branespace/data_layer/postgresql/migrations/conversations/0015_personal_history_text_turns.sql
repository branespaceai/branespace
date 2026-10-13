-- Admit the existing personal text-history profile without another work owner.
ALTER TABLE conversation_agent_turns
    DROP CONSTRAINT conversation_agent_turns_execution_profile_check;
ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_execution_profile_check
    CHECK (execution_profile IN (
        'agent.run.single_move.model_only.v1',
        'agent.run.single_move.conversation_history.model_only.v1'
    ));
CREATE INDEX conversation_turn_worker_state
    ON conversation_agent_turns(state, accepted_event_sequence)
    WHERE state IN ('queued', 'running', 'cancellation_requested');
