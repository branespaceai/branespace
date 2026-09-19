-- Preserve the exact trusted Web Shell presenter selected when a local HTTP
-- sequential conversation turn is accepted. Existing turns intentionally stay
-- unbound: no historical presenter authority can be inferred during upgrade.

ALTER TABLE conversation_agent_turns
ADD COLUMN web_presenter_session_id TEXT CHECK (
    web_presenter_session_id IS NULL
    OR (
        typeof(web_presenter_session_id) = 'text'
        AND length(web_presenter_session_id) = 36
        AND substr(web_presenter_session_id, 9, 1) = '-'
        AND substr(web_presenter_session_id, 14, 1) = '-'
        AND substr(web_presenter_session_id, 19, 1) = '-'
        AND substr(web_presenter_session_id, 24, 1) = '-'
        AND length(replace(web_presenter_session_id, '-', '')) = 32
        AND web_presenter_session_id NOT GLOB '*[^0123456789abcdef-]*'
        AND command_origin = 'local.http'
        AND execution_profile IN (
            'agent.run.sequential.trusted_host.v1',
            'agent.run.sequential.contextual_trusted_host.v1'
        )
    )
);

CREATE TRIGGER conversation_agent_turns_web_presenter_cross_product_insert
BEFORE INSERT ON conversation_agent_turns
WHEN
    (
        NEW.web_presenter_session_id IS NULL
        AND NEW.command_origin = 'local.http'
        AND NEW.execution_profile IN (
            'agent.run.sequential.trusted_host.v1',
            'agent.run.sequential.contextual_trusted_host.v1'
        )
    )
    OR (
        NEW.web_presenter_session_id IS NOT NULL
        AND (
            NEW.command_origin <> 'local.http'
            OR NEW.execution_profile NOT IN (
                'agent.run.sequential.trusted_host.v1',
                'agent.run.sequential.contextual_trusted_host.v1'
            )
        )
    )
BEGIN
    SELECT RAISE(
        ABORT,
        'conversation turn Web presenter binding does not match its origin and execution profile'
    );
END;

CREATE TRIGGER conversation_agent_turns_web_presenter_immutable
BEFORE UPDATE OF web_presenter_session_id ON conversation_agent_turns
WHEN NEW.web_presenter_session_id IS NOT OLD.web_presenter_session_id
BEGIN
    SELECT RAISE(ABORT, 'conversation turn Web presenter binding is immutable');
END;
