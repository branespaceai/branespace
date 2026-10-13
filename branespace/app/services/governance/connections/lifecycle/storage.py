"""Selected session composition for connection metadata commands."""

from contextlib import contextmanager

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.services.connections.service import ConnectionLifecycleService


def connection_storage(
    storage_provider: ConversationStorageProvider,
) -> ConversationStorageProvider:
    """Require the interface composed by the caller; never select an implementation."""
    if storage_provider is None:
        raise TypeError("connection services require a storage provider.")
    return storage_provider


class CurrentConnectionTransaction:
    """Let the existing lifecycle owner join an already validated writer scope."""

    def __init__(self, session, scope):
        self.session, self.scope = session, scope

    @contextmanager
    def transaction(self):
        self.session.require_participants(self.scope)
        yield self.scope
        self.session.require_participants(self.scope)


def selected_lifecycle_service(session, scope=None):
    return ConnectionLifecycleService(
        connections=session.connections,
        events=session.events,
        transactions=session if scope is None else CurrentConnectionTransaction(session, scope),
    )
