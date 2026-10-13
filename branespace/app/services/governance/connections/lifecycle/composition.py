"""Connection application commands composed with one required storage interface."""

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from . import commands, queries
from .storage import connection_storage


class ConnectionCommandService:
    def __init__(self, *, storage_provider: ConversationStorageProvider):
        self._storage = connection_storage(storage_provider)

    def create(self, **request):
        return commands.create_connection(storage_provider=self._storage, **request)

    def update(self, **request):
        return commands.update_connection(storage_provider=self._storage, **request)

    def disable(self, **request):
        return commands.disable_connection(storage_provider=self._storage, **request)

    def delete(self, **request):
        return commands.delete_connection(storage_provider=self._storage, **request)

    def set_default(self, **request):
        return commands.set_global_default_connection(storage_provider=self._storage, **request)

    def list(self, **request):
        return queries.list_connections(storage_provider=self._storage, **request)

    def inspect(self, **request):
        return queries.get_connection(storage_provider=self._storage, **request)
