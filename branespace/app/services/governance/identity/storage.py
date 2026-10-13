"""Selected local identity custody, with no network or vault work inside SQL."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def select_origin_storage(home, storage_provider=None):
    """Explicit host providers never consult or create a second home database."""
    if storage_provider is not None:
        return storage_provider
    try:
        return select_core_storage(home).conversation_storage()
    except CoreStorageUnavailable:
        raise ConversationStorageError("Origin identity storage is unavailable.") from None


@contextmanager
def origin_identity_session(provider, *, readonly=False, expected_history=None):
    """Read canonical identity and history in the exact participating boundary.

    A confirmed native commit followed by connection-close failure still loses
    the caller's acknowledgement. It must not become a safely retryable failure.
    """
    acknowledged = False
    try:
        with provider.session(readonly=readonly) as session:
            boundary = session.read_snapshot() if readonly else session.transaction()
            with boundary as scope:
                history = session.history.current(scope=scope)
                if expected_history is not None and history != expected_history:
                    raise CoreStorageUnavailable("Personal Core history changed.")
                identity = session.local_identity.read()
                if identity is None:
                    raise LocalIdentityUnavailable("Personal identity is unavailable.")
                yield session, identity, history, scope
            acknowledged = True
    except Exception:
        if acknowledged and not readonly:
            raise TransactionOutcomeUnknownError(
                "Local identity mutation acknowledgement is unavailable."
            ) from None
        raise
