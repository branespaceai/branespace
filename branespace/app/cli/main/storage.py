"""CLI storage composition preserving request validation before unavailable I/O."""

from contextlib import suppress

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError


def conversation_storage(selected):
    return _UnavailableStorage() if selected is None else selected.conversation_storage()


def invocation_storage_arguments(selected, *, include_memory=False):
    statistics = None
    if selected is not None:
        with suppress(Exception):
            statistics = selected.native_statistics_repository()
    arguments = dict(
        storage_provider=conversation_storage(selected), native_stats_repository=statistics
    )
    if include_memory:
        arguments["memory_native_vector_layouts"] = (
            None if selected is None else selected.memory_native_vector_layouts()
        )
    return arguments


class _UnavailableStorage:
    def runtime_session(self, *, readonly=False):
        raise PluginConfigurationStorageError("Core storage binding has not been initialized.")

    def session(self, *, readonly=False, wait_for_locks=True):
        raise ConversationStorageError("Core storage binding has not been initialized.")
