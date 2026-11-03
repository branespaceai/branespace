"""Selected local identity custody, with no network or vault work inside SQL."""

import sys
from contextlib import contextmanager

from branespace.app.runtime.storage.selection import close_selected_storage, select_core_storage
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def capture_origin_storage(home, storage_provider=None):
    """Return an explicit owner only for a standalone retained identity consumer."""
    if storage_provider is not None:
        return storage_provider, None
    try:
        selected = select_core_storage(home)
    except CoreStorageUnavailable:
        raise ConversationStorageError("Origin identity storage is unavailable.") from None
    try:
        return selected.conversation_storage(), selected
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise


@contextmanager
def origin_storage_scope(home, storage_provider=None):
    provider, owned = capture_origin_storage(home, storage_provider)
    try:
        yield provider
    finally:
        if owned is not None:
            close_selected_storage(owned, error=sys.exception())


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
