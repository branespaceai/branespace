"""One selected snapshot for the facts preceding runtime registration."""

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events


def selected_runtime_facts(provider, *, expected_history=None):
    try:
        with provider.runtime_session(readonly=True) as session, session.read_snapshot():
            return runtime_facts_in_snapshot(session, expected_history=expected_history)
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ValueError,
        KeyError,
        TypeError,
    ):
        raise PluginConfigurationStorageError(
            "Selected runtime storage facts are unavailable."
        ) from None


def runtime_facts_in_snapshot(session, *, expected_history=None):
    """Read runtime facts using the caller's existing selected snapshot."""
    history = session.history.require_current(expected_history)
    cursor = session.preparation_changes.read(runtime_only=True).cursor
    records = session.lifecycle.list_records()
    statuses = activation_statuses_from_events(
        session.events.list_events_by_type(
            event_types=(
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            )
        )
    )
    return cursor, records, statuses, history
