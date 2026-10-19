"""Retained local runtime authority before contextual input materialization."""

from branespace.app.services.agents.runs.core.bindings import prepare_agent_run_surface_binding
from branespace.app.services.agents.runs.core.model_authority import (
    AgentRunModelAuthorityError,
    require_prepared_agent_run_conversation_history_authority_in_transaction,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.extensions.runtime import current_runtime_loading_result
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN


def contextual_materialization_authority(*, home, runtime_snapshot, claimed):
    """Bind the sealed selection to the actual registered runtime, without effects."""
    try:
        if (
            claimed.execution_profile
            != AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
        ):
            raise ValueError("Contextual execution profile is required.")
        runtime = current_runtime_loading_result(runtime_snapshot)
        prepared = prepare_agent_run_surface_binding(
            runtime_snapshot=runtime,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            agent_provider_id=claimed.selection.agent_provider_id,
            model_provider_id=claimed.selection.model_provider_id,
            model_id=claimed.selection.model_id,
            execution_profile=claimed.execution_profile,
        )
        if (
            prepared.agent_provider_plugin_id != claimed.selection.agent_provider_plugin_id
            or prepared.model_provider_plugin_id != claimed.selection.model_provider_plugin_id
        ):
            raise ValueError("The retained provider binding differs from the accepted selection.")
        publication = runtime._publication_metadata
        if publication is None or publication.home != resolve_home(home):
            raise ValueError("The retained authority runtime is unavailable.")
    except ValueError, AgentRunModelAuthorityError:
        raise AgentSessionUnavailable("Contextual input authority is unavailable.") from None

    def require_current(session, scope):
        try:
            session.require_participants(scope)
            session.preparation_changes.require_runtime_current(publication.cursor, scope=scope)
            require_prepared_agent_run_conversation_history_authority_in_transaction(
                grants=session.scoped_permissions,
                runtime_snapshot=runtime,
                prepared=prepared,
            )
        except ValueError, AgentRunModelAuthorityError, ProfilePreparationChangesUnavailable:
            raise AgentSessionUnavailable("Contextual input authority is unavailable.") from None

    return require_current
