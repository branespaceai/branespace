"""Explicit operator provisioning; authentication never mutates membership."""

from dataclasses import replace

from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_PROVISIONED,
    MEMBERSHIP_ACTIVATED,
    MEMBERSHIP_REVOKED,
    ExternalIdentityKey,
    ManagedIdentityDenied,
    ManagedIdentityError,
    ManagedMembership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.governance.managed_identity import ManagedIdentityStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


def require_active_membership(
    store: ManagedIdentityStore, key: ExternalIdentityKey
) -> ManagedMembership:
    """Call inside the admission transaction; a returned value is not a bearer."""
    membership = store.get_binding(key)
    if membership is None or membership.state != "active":
        raise ManagedIdentityDenied("No active managed membership is available.")
    return membership


def require_membership_history(membership, event, history: CoreHistoryAdmission) -> None:
    """A canonical active membership must be reconfirmed after a restore.

    The caller first validates the binding through its store, then supplies the
    exact source fact and canonical history from the same admission transaction.
    Neither an active projection nor a repeated no-op command renews authority.
    """
    if (
        type(history) is not CoreHistoryAdmission
        or membership.state != "active"
        or event is None
        or event.id != membership.source_event_id
        or event.source != IDENTITY_EVENT_SOURCE
        or event.event_type not in {MANAGED_PROVISIONED, MEMBERSHIP_ACTIVATED}
        or event.payload
        != (
            membership.provision_payload()
            if event.event_type == MANAGED_PROVISIONED
            else membership.state_payload()
        )
        or history.transition_sequence is not None
        and event.sequence <= history.transition_sequence
    ):
        raise ManagedIdentityDenied("Current-history membership is unavailable.")


class ManagedIdentityRegistry:
    def __init__(
        self,
        *,
        identities: ManagedIdentityStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._identities = identities
        self._registry = registry
        self._events = events
        self._transactions = transactions

    def provision(
        self, key: ExternalIdentityKey, *, actor_id: str, scope: TransactionScope
    ) -> ManagedMembership:
        self._transactions.require_active(scope)
        existing = self._identities.get_binding(key)
        if existing is not None:
            if existing.state != "active":
                raise ManagedIdentityDenied("Revoked membership requires explicit activation.")
            return existing
        principal = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=PRINCIPAL_BRANE_TYPE, actor_id=actor_id
        )
        space = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=PRIVATE_SPACE_BRANE_TYPE, actor_id=actor_id
        )
        ownership = self._registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
            ),
            actor_id=actor_id,
        )
        event = self._events.append(
            event_type=MANAGED_PROVISIONED,
            actor_id=actor_id,
            source=IDENTITY_EVENT_SOURCE,
            payload={
                "context_id": key.context_id,
                "issuer": key.issuer,
                "subject": key.subject,
                "principal_id": principal.id,
                "private_space_id": space.id,
                "ownership_relation_id": ownership.id,
                "state": "active",
                "revision": 1,
            },
        )
        membership = ManagedMembership(
            key,
            PrincipalScope(principal.id, space.id),
            ownership.id,
            event.id,
            "active",
            1,
            event.id,
        )
        self._identities.create_membership(membership, scope=scope)
        return membership

    def set_state(
        self,
        key: ExternalIdentityKey,
        *,
        state: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> ManagedMembership:
        self._transactions.require_active(scope)
        if state not in {"active", "revoked"}:
            raise ManagedIdentityError("Managed membership state is invalid.")
        existing = self._identities.get_binding(key)
        if existing is None:
            raise ManagedIdentityDenied("Managed membership is not provisioned.")
        if type(expected_revision) is not int or expected_revision != existing.revision:
            raise ManagedIdentityError("Managed membership revision changed.")
        if existing.state == state:
            return existing
        updated = replace(existing, state=state, revision=existing.revision + 1)
        event = self._events.append(
            event_type=MEMBERSHIP_ACTIVATED if state == "active" else MEMBERSHIP_REVOKED,
            actor_id=actor_id,
            source=IDENTITY_EVENT_SOURCE,
            payload=updated.state_payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._identities.set_membership(updated, expected_revision=existing.revision, scope=scope)
        return updated
