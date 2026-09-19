ALTER TABLE conversation_agent_turns
ADD COLUMN conversation_authority_agent_provider_id TEXT CHECK (
    conversation_authority_agent_provider_id IS NULL
    OR (
        typeof(conversation_authority_agent_provider_id) = 'text'
        AND length(CAST(conversation_authority_agent_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND conversation_authority_agent_provider_id = trim(
            conversation_authority_agent_provider_id
        )
        AND instr(conversation_authority_agent_provider_id, char(0)) = 0
    )
);

ALTER TABLE conversation_agent_turns
ADD COLUMN conversation_authority_agent_provider_plugin_id TEXT CHECK (
    conversation_authority_agent_provider_plugin_id IS NULL
    OR (
        typeof(conversation_authority_agent_provider_plugin_id) = 'text'
        AND length(
            CAST(conversation_authority_agent_provider_plugin_id AS BLOB)
        ) BETWEEN 1 AND 255
        AND conversation_authority_agent_provider_plugin_id = trim(
            conversation_authority_agent_provider_plugin_id
        )
        AND instr(conversation_authority_agent_provider_plugin_id, char(0)) = 0
    )
);

UPDATE conversation_agent_turns
SET
    conversation_authority_agent_provider_id = agent_provider_id,
    conversation_authority_agent_provider_plugin_id = agent_provider_plugin_id;

CREATE TRIGGER conversation_agent_turns_authority_provider_required_insert
BEFORE INSERT ON conversation_agent_turns
WHEN
    NEW.conversation_authority_agent_provider_id IS NULL
    OR NEW.conversation_authority_agent_provider_plugin_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'conversation turn authority Agent provider is required');
END;

CREATE TRIGGER conversation_agent_turns_authority_provider_immutable
BEFORE UPDATE OF
    conversation_authority_agent_provider_id,
    conversation_authority_agent_provider_plugin_id
ON conversation_agent_turns
WHEN
    NEW.conversation_authority_agent_provider_id IS NOT OLD.conversation_authority_agent_provider_id
    OR NEW.conversation_authority_agent_provider_plugin_id IS NOT OLD.conversation_authority_agent_provider_plugin_id
BEGIN
    SELECT RAISE(ABORT, 'conversation turn authority Agent provider is immutable');
END;
