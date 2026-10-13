"""Operator commands and caller-owned session composition for managed identity."""

from collections.abc import Iterator
from contextlib import contextmanager

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityError,
    ManagedIdentityOutcomeUnknown,
    ManagedMembership,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.branes.managed_identity import ManagedIdentityRegistry
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(f"kernel.identity.{action}", (LOCAL_CLI_COMMAND_ORIGIN,))
        for action in ("provision", "activate", "revoke")
    )
)


def registry_for_session(session: ConversationStorageSession) -> ManagedIdentityRegistry:
    """No connection or transaction is opened; the caller owns coherent admission."""
    return ManagedIdentityRegistry(
        identities=session.managed_identities,
        registry=BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        ),
        events=session.events,
        transactions=session.transactions,
    )


def run_managed_identity_command(
    *,
    provider: ConversationStorageProvider,
    key: ExternalIdentityKey,
    action: str,
    actor_id: str,
    command_origin: str | None,
    expected_revision: int | None = None,
) -> ManagedMembership:
    """Explicit operator mutation. Login verification must never call this path."""
    _require_command(action, command_origin)
    with _identity_transaction(provider) as (session, scope):
        return run_managed_identity_in_transaction(
            session=session,
            transaction_scope=scope,
            key=key,
            action=action,
            actor_id=actor_id,
            command_origin=command_origin,
            expected_revision=expected_revision,
        )


@contextmanager
def _identity_transaction(
    provider: ConversationStorageProvider,
) -> Iterator[tuple[ConversationStorageSession, TransactionScope]]:
    try:
        with provider.session() as session, session.transaction() as scope:
            yield session, scope
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise ManagedIdentityOutcomeUnknown(
            "Managed identity outcome is unconfirmed; inspect its exact binding before retrying."
        ) from None
    except (
        BraneValidationError,
        EventValidationError,
        ResourceAuthorityError,
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
    ):
        raise ManagedIdentityError(
            "Managed identity storage is unavailable or inconsistent."
        ) from None


def run_managed_identity_in_transaction(
    *, session, transaction_scope, key, action, actor_id, command_origin, expected_revision=None
):
    """Apply explicit operator policy inside the caller's current namespace permit."""
    _require_command(action, command_origin)
    session.require_participants(transaction_scope)
    registry = registry_for_session(session)
    if action == "provision":
        return registry.provision(key, actor_id=actor_id, scope=transaction_scope)
    return registry.set_state(
        key,
        state="active" if action == "activate" else "revoked",
        expected_revision=expected_revision,
        actor_id=actor_id,
        scope=transaction_scope,
    )


def run_local_managed_identity_command(
    *,
    provider: ConversationStorageProvider,
    key: ExternalIdentityKey,
    action: str,
    command_origin: str | None,
    expected_revision: int | None = None,
) -> ManagedMembership:
    """Resolve the local actor and membership in one admitted transaction."""
    _require_command(action, command_origin)
    with _identity_transaction(provider) as (session, scope):
        try:
            actor = session.local_identity.read()
        except LocalIdentityUnavailable:
            raise ManagedIdentityError("Local operator identity is unavailable.") from None
        if actor is None:
            raise ManagedIdentityError("Initialize the local operator home before provisioning.")
        return run_managed_identity_in_transaction(
            session=session,
            transaction_scope=scope,
            key=key,
            action=action,
            actor_id=actor.principal_id,
            command_origin=command_origin,
            expected_revision=expected_revision,
        )


def _require_command(action: str, origin: str | None) -> None:
    try:
        _POLICY.require_allowed(CommandRequest(f"kernel.identity.{action}", origin))
    except CommandPolicyDenied, CommandValidationError:
        raise ManagedIdentityError(
            "Managed identity operation requires local operator authority."
        ) from None


def inspect_local_managed_identity(
    *,
    provider: ConversationStorageProvider,
    key: ExternalIdentityKey,
    command_origin: str | None,
) -> ManagedMembership | None:
    """Operator inspection only; this snapshot is not later request authority."""
    if command_origin != LOCAL_CLI_COMMAND_ORIGIN:
        raise ManagedIdentityError("Managed identity inspection requires local operator authority.")
    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.managed_identities.get_binding(key)
    except (
        BraneValidationError,
        EventValidationError,
        ResourceAuthorityError,
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
    ):
        raise ManagedIdentityError(
            "Managed identity storage is unavailable or inconsistent."
        ) from None
