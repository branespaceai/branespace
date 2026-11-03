"""Personal identity composition in the caller's admitted Core storage session."""

from pathlib import Path

from branespace.kernel.domain.governance.identity import LocalIdentity, LocalIdentityUnavailable
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import TransactionError, TransactionScope
from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
from branespace.kernel.services.branes.service import BraneRegistryService


def initialize_local_identity_in_session(
    session: ConversationStorageSession, *, scope: TransactionScope
) -> LocalIdentity:
    """Trusted personal initialization only; never infer this from a read or login."""
    session.require_participants(scope)
    identity = LocalIdentityBootstrap(
        identities=session.local_identity,
        registry=BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        ),
        events=session.events,
        transactions=session.transactions,
    ).ensure_in_current_transaction(scope=scope)
    session.require_participants(scope)
    return identity


def initialize_local_identity(home: Path) -> LocalIdentity:
    """Reconcile only an already admitted personal home; blank bootstrap supplies its session."""
    from branespace.app.runtime.storage.selection import (
        conversation_storage_scope,
        report_storage_cleanup_failure,
    )

    acknowledged = False
    try:
        with conversation_storage_scope(home) as provider:
            with provider.session() as session, session.transaction() as scope:
                identity = initialize_local_identity_in_session(session, scope=scope)
            acknowledged = True
    except Exception:
        if not acknowledged:
            raise
        report_storage_cleanup_failure()
    return identity


def read_local_identity(home: Path) -> LocalIdentity | None:
    from branespace.app.runtime.storage.selection import conversation_storage_scope

    try:
        with (
            conversation_storage_scope(home) as provider,
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            return session.local_identity.read()
    except (
        BraneValidationError,
        EventValidationError,
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
    ) as exc:
        raise LocalIdentityUnavailable("Local identity is unavailable.") from exc
