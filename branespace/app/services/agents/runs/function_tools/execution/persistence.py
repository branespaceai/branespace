"""Launch composition from the mounted generation's captured Core provider."""

from dataclasses import dataclass

from branespace.app.services.agents.sessions.personal.storage import SELECTED_FUNCTION_TOOL_PROFILES
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)


@dataclass(frozen=True)
class FunctionToolExecutionStorage:
    provider: ConversationStorageProvider
    session: ConversationStorageSession
    history: CoreHistoryAdmission


def open_function_tool_execution_storage(resources, prepared):
    profile = prepared.profile
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    session = resources.enter_context(provider.session())
    history = prepared.computer._storage_history
    with session.read_snapshot():
        session.history.require_current(history)
    admitted = (
        profile.record.document.execution_profile in SELECTED_FUNCTION_TOOL_PROFILES
        and all(
            tool.binding.payload["authentication_class"]
            in {"none", "static_bearer", "oauth_bearer"}
            for tool in profile.remote_tools
        )
        and history is not None
    )
    if not admitted:
        raise ValueError("function_tool_execution_storage_unavailable")
    return FunctionToolExecutionStorage(provider, session, history)
