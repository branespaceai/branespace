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


def has_connection_history(provider, expected_history):
    return expected_history is not None or any(
        getattr(provider, name, None) is not None
        for name in (
            "expected_identity",
            "expected_revision",
            "expected_history",
        )
    )


@contextmanager
def connection_read_session(provider, *, expected_history=None):
    """One admitted snapshot for the complete current metadata read.

    Repositories share its history and standing facts. The native owner still
    acquires current admission and confirms the read and cleanup before return;
    nothing from this scope authorizes a subsequent catalog or tool dispatch.
    """
    # Standalone callers can deliberately supply an unselected provider. Keep
    # their original full admission; do not discover a pin and use it to admit
    # itself, or fall back after a selected phase fails.
    if not has_connection_history(provider, expected_history):
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            yield storage
        return
    with (
        provider.phase_session(readonly=True, expected_history=expected_history) as owner,
        owner.admitted_read() as (storage, _),
    ):
        yield storage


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
