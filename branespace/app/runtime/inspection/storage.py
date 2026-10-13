"""Selected Core health facts for local startup and the status projection."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_statuses_from_events,
)

_ZERO_ID = "00000000-0000-4000-8000-000000000000"


@dataclass(frozen=True)
class SelectedCoreStatus:
    available: bool
    lifecycle_records: tuple[PluginLifecycleRecord, ...] = ()
    activation_statuses: Mapping[str, PluginActivationStatus] | None = None
    grant_counts: tuple[int, int] = (0, 0)
    grant_count_bounded: bool = False


def selected_conversation_storage(home, storage_provider=None):
    if storage_provider is not None:
        return storage_provider
    return select_core_storage(home).conversation_storage()


def require_selected_core_ready(storage_provider):
    """Verify the retained provider, namespace/history and required Core readers."""
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        _require_substrate_readers(session)


def _require_substrate_readers(session):
    # These bounded reads exercise the actual owners. Constructing adapters alone
    # does not establish that their selected durable state can be opened.
    event_results = session.events.read_results_after(after_sequence=0, limit=1)
    if any(result.error is not None or result.event is None for result in event_results):
        raise ValueError("selected event ledger is invalid")
    session.branes.list_branes(limit=1)
    relation_results = session.relations.read_results_for_target(
        target_type="brane", target_id=_ZERO_ID, limit=1
    )
    if any(result.error is not None for result in relation_results):
        raise ValueError("selected relation registry is invalid")
    session.runtime.get_job(_ZERO_ID)
    session.runtime.get_run(_ZERO_ID)
    session.runtime.get_move(_ZERO_ID)


def read_selected_core_status(home, *, storage_provider=None):
    """No partial snapshot, raw driver error, or fallback database is disclosed."""
    try:
        provider = selected_conversation_storage(home, storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            _require_substrate_readers(session)
            lifecycle = session.lifecycle.list_records(limit=1001)
            if len(lifecycle) > 1000:
                raise ValueError("status lifecycle inventory exceeds its bound")
            activation_events = session.events.list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                ),
                limit=10001,
            )
            if len(activation_events) > 10000:
                raise ValueError("status activation inventory exceeds its bound")
            activations = activation_statuses_from_events(activation_events)
            grants = session.permissions.list_filtered_grants(limit=100)
            result = SelectedCoreStatus(
                True,
                lifecycle,
                activations,
                (sum(grant.status.value == "active" for grant in grants), len(grants)),
                len(grants) == 100,
            )
        return result
    except Exception:
        return SelectedCoreStatus(False)
