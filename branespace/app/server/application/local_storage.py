"""Retained local-server storage readiness and the admitted legacy owner gate."""

from contextlib import contextmanager

from branespace.app.runtime.inspection.storage import require_selected_core_ready
from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
    close_selected_storage,
    select_core_storage,
)
from branespace.app.services.agents.sequential_presets.storage import SequentialProfileStorage
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage


def compose_local_core_storage(home):
    selected = select_core_storage(home)
    try:
        conversations = selected.conversation_storage()
        require_selected_core_ready(conversations)
    except BaseException as error:
        _close_failed_composition(selected, error)
        raise
    # The host admits a logical Core profile independently of its native engine.
    full_personal = selected.binding.profile == FULL_CORE_PROFILE
    return selected, conversations, full_personal


def _close_failed_composition(selected, error):
    close_selected_storage(selected, error=error)


@contextmanager
def storage_for_composition(home):
    """Transfer a composed owner to the server lifespan only after composition succeeds."""
    selected, conversations, full_personal = compose_local_core_storage(home)
    try:
        yield selected, conversations, full_personal
    except BaseException as error:
        _close_failed_composition(selected, error)
        raise


def compose_agent_session_service(
    home, source_roots, provider, *, full_personal, native_statistics, expected_history=None
):
    """Retain startup's provider and its existing execution-profile admission."""
    return AgentSessionService(
        app_home=home,
        plugin_source_roots=source_roots,
        storage_provider=provider,
        execution_storage=PersonalExecutionStorage(
            provider, full_personal, native_statistics, expected_history=expected_history
        ),
    )


def optional_native_statistics(selected):
    """Statistics composition may not prevent an otherwise admitted Core from starting."""
    try:
        return selected.native_statistics_repository()
    except Exception:
        return None


def compose_sequential_profile_storage(provider, *, full_personal):
    """Retain startup's admitted profile without selecting another provider."""
    return SequentialProfileStorage(provider, _legacy_local_reads_allowed=full_personal)
