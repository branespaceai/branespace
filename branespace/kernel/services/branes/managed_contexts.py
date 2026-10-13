"""Local context lifecycle after trusted composition verifies a remote join.

No method authenticates a person, calls a service or grants remote access.
The caller supplies fresh proof for join/rejoin and owns commit and readback.
"""

from dataclasses import replace

from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_CONTEXT_BRANE_TYPE,
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    MANAGED_CONTEXT_OWNER_RELATION,
    MANAGED_CONTEXT_REJOINED,
    LocalManagedContext,
    ManagedContextConfiguration,
    ManagedContextError,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.governance.managed_contexts import ManagedContextStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class ManagedContextRegistry:
    def __init__(
        self,
        *,
        contexts: ManagedContextStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._contexts = contexts
        self._registry = registry
        self._events = events
        self._transactions = transactions

    def join(
        self,
        local_principal_id: str,
        configuration: ManagedContextConfiguration,
        remote_scope: PrincipalScope,
        *,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedContext:
        self._transactions.require_active(scope)
        existing = self._contexts.find_exact(local_principal_id, configuration, remote_scope)
        if existing is not None:
            if existing.state != "active":
                raise ManagedContextError("A left context requires explicit verified rejoin.")
            return existing
        brane = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=MANAGED_CONTEXT_BRANE_TYPE, actor_id=actor_id
        )
        relation = self._registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=MANAGED_CONTEXT_OWNER_RELATION,
            participants=(
                RelationParticipant("owner", RelationTargetType.BRANE, local_principal_id, 1),
                RelationParticipant("context", RelationTargetType.BRANE, brane.id, 2),
            ),
            actor_id=actor_id,
        )
        payload = {
            "context_id": brane.id,
            "ownership_relation_id": relation.id,
            "local_principal_id": local_principal_id,
            "configuration": configuration.payload(),
            "remote_principal_id": remote_scope.principal_id,
            "remote_private_space_id": remote_scope.private_space_id,
            "state": "active",
            "revision": 1,
        }
        event = self._events.append(
            event_type=MANAGED_CONTEXT_JOINED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
        context = LocalManagedContext(
            brane.id,
            relation.id,
            local_principal_id,
            configuration,
            remote_scope,
            "active",
            1,
            event.id,
            event.id,
        )
        self._contexts.create(context, scope=scope)
        return context

    def leave(
        self,
        context_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedContext:
        current = self._current(context_id, local_principal_id, expected_revision, scope)
        return self._transition(current, "left", MANAGED_CONTEXT_LEFT, actor_id, scope)

    def rejoin(
        self,
        context_id: str,
        *,
        local_principal_id: str,
        configuration: ManagedContextConfiguration,
        remote_scope: PrincipalScope,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedContext:
        current = self._current(context_id, local_principal_id, expected_revision, scope)
        if current.configuration != configuration or current.remote_scope != remote_scope:
            raise ManagedContextError("Verified rejoin identity or trust configuration differs.")
        return self._transition(current, "active", MANAGED_CONTEXT_REJOINED, actor_id, scope)

    def _current(self, context_id, local_principal_id, expected_revision, scope):
        self._transactions.require_active(scope)
        current = self._contexts.get(context_id, local_principal_id=local_principal_id)
        if current is None:
            raise ManagedContextError("Managed context is unavailable.")
        if type(expected_revision) is not int or expected_revision != current.revision:
            raise ManagedContextError("Managed context revision changed.")
        return current

    def _transition(self, current, state, event_type, actor_id, scope):
        if current.state == state:
            return current
        updated = replace(current, state=state, revision=current.revision + 1)
        event = self._events.append(
            event_type=event_type,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=updated.payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._contexts.update(updated, expected_revision=current.revision, scope=scope)
        return updated
