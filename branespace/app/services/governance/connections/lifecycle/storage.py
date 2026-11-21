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


@contextmanager
def connection_read_session(provider, *, expected_history=None, runtime_cursor=None):
    """One admitted snapshot for the complete current metadata read.

    Repositories share its history and standing facts. The native owner still
    acquires current admission and confirms the read and cleanup before return;
    nothing from this scope authorizes a subsequent catalog or tool dispatch.
    """
    # Standalone callers can deliberately supply an unselected provider. Keep
    # their original full admission; do not discover a pin and use it to admit
    # itself, or fall back after a selected phase fails.
    if expected_history is None and all(getattr(provider, name, None) is None for name in (
        "expected_identity", "expected_revision", "expected_history",
    )):
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            yield storage
        return
    from branespace.app.runtime.storage.selection import preparation_admission

    with provider.phase_session(readonly=True, expected_history=expected_history) as owner:
        boundary = (owner.admitted_read() if runtime_cursor is None else
                    preparation_admission(provider, owner, writer=False, runtime_hint=runtime_cursor))
        with boundary as (storage, _):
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
