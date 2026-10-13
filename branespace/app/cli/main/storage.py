"""CLI storage composition preserving request validation before unavailable I/O."""

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError


def conversation_storage(selected):
    return _UnavailableStorage() if selected is None else selected.conversation_storage()


class _UnavailableStorage:
    def runtime_session(self, *, readonly=False):
        raise PluginConfigurationStorageError("Core storage binding has not been initialized.")

    def session(self, *, readonly=False, wait_for_locks=True):
        raise ConversationStorageError("Core storage binding has not been initialized.")
