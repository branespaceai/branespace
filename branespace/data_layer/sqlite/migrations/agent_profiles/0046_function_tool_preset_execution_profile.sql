-- Project the already canonical execution_profile selection independently of
-- the tool set. An empty set must retain its text/contextual identity too.
ALTER TABLE agent_run_sequential_composition_presets
ADD COLUMN function_tool_execution_profile TEXT CHECK (
    function_tool_execution_profile IS NULL
    OR (
        family = 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1'
        AND function_tool_execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1'
        )
    )
);

-- The pre-0046 implementation admitted only this text profile and wrote that
-- exact execution_profile in every canonical create/replace event. No event,
-- revision, binding, permission, computer selection, or legacy default changes.
UPDATE agent_run_sequential_composition_presets
SET function_tool_execution_profile =
    'agent.run.sequential.conversation_function_tools_trusted_host.v1'
WHERE family = 'agent.run.composition_preset.sequential_function_tools_trusted_host.v1';
