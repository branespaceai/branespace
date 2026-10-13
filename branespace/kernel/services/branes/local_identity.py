"""Offline identity bootstrap under ADR-173, with no authentication side effects."""

from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    LOCAL_IDENTITY_EVENT_TYPE,
    LOCAL_OPERATOR_BINDING,
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    LocalIdentity,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.governance.identity import LocalIdentityStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class LocalIdentityBootstrap:
    """Core owns this security invariant before plugins or online identity exist."""

    def __init__(
        self,
        *,
        identities: LocalIdentityStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._identities = identities
        self._registry = registry
        self._events = events
        self._transactions = transactions

    def ensure(self) -> LocalIdentity:
        # Recheck under write serialization: concurrent initialization must
        # either see the same identity or commit the complete graph exactly once.
        with self._transactions.transaction() as scope:
            return self.ensure_in_current_transaction(scope=scope)

    def ensure_in_current_transaction(self, *, scope: TransactionScope) -> LocalIdentity:
        self._transactions.require_active(scope)
        existing = self._identities.read()
        if existing is not None:
            return existing
        principal = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=PRINCIPAL_BRANE_TYPE, actor_id=LOCAL_OPERATOR_BINDING
        )
        space = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=PRIVATE_SPACE_BRANE_TYPE, actor_id=LOCAL_OPERATOR_BINDING
        )
        ownership = self._registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
            ),
            actor_id=LOCAL_OPERATOR_BINDING,
        )
        event = self._events.append(
            event_type=LOCAL_IDENTITY_EVENT_TYPE,
            actor_id=LOCAL_OPERATOR_BINDING,
            source=IDENTITY_EVENT_SOURCE,
            payload={
                "local_binding": LOCAL_OPERATOR_BINDING,
                "principal_id": principal.id,
                "private_space_id": space.id,
                "ownership_relation_id": ownership.id,
            },
        )
        identity = LocalIdentity(principal.id, space.id, ownership.id, event.id)
        self._identities.create(identity, scope=scope)
        return identity
