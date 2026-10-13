-- Preserve the existing mandatory-context function-tool profile on selected storage.
ALTER TABLE conversation_agent_turns
    DROP CONSTRAINT conversation_agent_turns_execution_profile_check;
ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_execution_profile_check
    CHECK (execution_profile IN (
        'agent.run.single_move.model_only.v1',
        'agent.run.single_move.contextual.v1',
        'agent.run.single_move.conversation_history.model_only.v1',
        'agent.run.single_move.conversation_history.contextual.v1',
        'agent.run.sequential.conversation_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
        'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4',
        'agent.run.sequential.conversation_tools_trusted_host.v4',
        'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
    ));
ALTER TABLE conversation_agent_turns
    DROP CONSTRAINT conversation_agent_turns_web_presenter_session_id_check;
ALTER TABLE conversation_agent_turns ADD CONSTRAINT conversation_agent_turns_web_presenter_session_id_check
    CHECK (web_presenter_session_id IS NULL OR (
        web_presenter_session_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        AND command_origin = 'local.http'
        AND execution_profile IN (
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4',
            'agent.run.sequential.conversation_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
        )
    ));
