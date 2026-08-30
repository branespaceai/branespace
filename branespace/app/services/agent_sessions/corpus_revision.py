from __future__ import annotations

from pathlib import Path

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    read_latest_event_sequence_by_types,
    read_latest_plugin_event_sequence_by_types,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
)

from .commands import AgentSessionUnavailable

# ADR-140 invalidates semantic projections for every canonical Agent-session
# metadata or turn lifecycle change. The separate provider vocabulary below
# adds only exact lifecycle/runtime-artifact facts for the selected first-party
# semantic provider. Other plugin/runtime events and the generic event ledger
# remain excluded: callers receive only a monotonic cursor and never a
# transcript, event type, identifier, or payload.
AGENT_SESSION_CORPUS_REVISION_EVENT_TYPES = (
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)
SPATIAL_SEMANTIC_PROVIDER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
SPATIAL_SEMANTIC_PROVIDER_REVISION_EVENT_TYPES = (
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    # A failed activation is the canonical deactivation fact in the current
    # lifecycle projection and therefore changes provider availability.
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
)


def read_agent_session_corpus_revision(*, app_home: Path) -> int:
    try:
        path = database_path(app_home)
        session_revision = read_latest_event_sequence_by_types(
            path,
            event_types=AGENT_SESSION_CORPUS_REVISION_EVENT_TYPES,
        )
        provider_revision = read_latest_plugin_event_sequence_by_types(
            path,
            event_types=SPATIAL_SEMANTIC_PROVIDER_REVISION_EVENT_TYPES,
            plugin_id=SPATIAL_SEMANTIC_PROVIDER_PLUGIN_ID,
        )
        return max(session_revision, provider_revision)
    except (EventReadError, OSError) as exc:
        raise AgentSessionUnavailable("Agent session corpus revision is unavailable.") from exc
