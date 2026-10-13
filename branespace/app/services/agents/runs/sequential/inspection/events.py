"""Short-lived callback fact reads against the execution's selected Core history."""

from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


class SelectedSequentialEventReader:
    """Retain provider/history rather than a connection across worker callbacks."""

    def __init__(
        self,
        *,
        storage_provider: ConversationStorageProvider,
        expected_history: CoreHistoryAdmission | None,
    ):
        self._provider = storage_provider
        self._history = expected_history

    def _read(self, operation):
        with self._provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(self._history)
            result = operation(storage.events)
            storage.history.require_current(history)
            return result

    def get_event(self, event_id):
        return self._read(lambda events: events.get_event(event_id))

    def list_events_by_type(self, **filters):
        return self._read(lambda events: events.list_events_by_type(**filters))
