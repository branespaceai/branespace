"""Local enrollment custody; remote proof never becomes reusable admission."""

from dataclasses import replace

from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_BRANE_TYPE,
    LOCAL_NODE_CONTEXT_RELATION,
    LOCAL_NODE_PREPARED,
    LOCAL_NODE_PROVED,
    LOCAL_NODE_VAULT_CONFIRMED,
    LocalManagedNodeBinding,
    LocalNodeBindingError,
    NodeEnrollmentManifest,
    require_local_node_context,
    require_local_node_transition,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.governance.local_nodes import (
    LocalNodeBindingStore,
    LocalNodeProofOwner,
)
from branespace.kernel.ports.governance.managed_contexts import ManagedContextStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class LocalNodeBindingRegistry:
    def __init__(
        self,
        *,
        nodes: LocalNodeBindingStore,
        contexts: ManagedContextStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ):
        self._nodes, self._contexts = nodes, contexts
        self._registry, self._events, self._transactions = registry, events, transactions

    def prepare(
        self,
        context_id: str,
        *,
        local_principal_id: str,
        expected_context_revision: int,
        manifest: NodeEnrollmentManifest,
        secret_ref: SecretRef,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedNodeBinding:
        self._transactions.require_active(scope)
        context = self._contexts.get(context_id, local_principal_id=local_principal_id)
        self._active_context(context, expected_context_revision)
        if self._nodes.for_context(context_id, local_principal_id=local_principal_id) is not None:
            raise LocalNodeBindingError("Context already has node custody; inspect it.")
        brane = self._registry.create_brane_in_current_transaction(
            scope=scope, brane_type=LOCAL_NODE_BRANE_TYPE, actor_id=actor_id
        )
        relation = self._registry.create_relation_in_current_transaction(
            scope=scope,
            relation_type=LOCAL_NODE_CONTEXT_RELATION,
            participants=(
                RelationParticipant("context", RelationTargetType.BRANE, context_id, 1),
                RelationParticipant("node_binding", RelationTargetType.BRANE, brane.id, 2),
            ),
            actor_id=actor_id,
        )
        # Event IDs are assigned by the canonical appender; use brane UUID only
        # as a temporary valid value while constructing the event-free payload.
        binding = LocalManagedNodeBinding(
            brane.id,
            relation.id,
            local_principal_id,
            context_id,
            context.revision,
            context.configuration.digest,
            manifest,
            secret_ref,
            False,
            "prepared",
            None,
            None,
            1,
            brane.id,
            brane.id,
        )
        require_local_node_context(binding, context)
        event = self._events.append(
            event_type=LOCAL_NODE_PREPARED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=binding.payload(),
        )
        binding = replace(binding, prepared_event_id=event.id, source_event_id=event.id)
        self._nodes.create(binding, scope=scope)
        return binding

    def confirm_vault(
        self,
        binding_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedNodeBinding:
        """Trusted caller has read back the exact secret; no wire boolean authorizes this."""
        current = self._current(binding_id, local_principal_id, expected_revision, scope)
        if current.vault_confirmed:
            return current
        return self._write(
            current, LOCAL_NODE_VAULT_CONFIRMED, actor_id, scope, vault_confirmed=True
        )

    def activate(
        self,
        binding_id: str,
        *,
        local_principal_id: str,
        expected_revision: int,
        expected_context_revision: int,
        node_id: str,
        node_revision: int,
        owner: LocalNodeProofOwner,
        actor_id: str,
        scope: TransactionScope,
    ) -> LocalManagedNodeBinding:
        current = self._current(binding_id, local_principal_id, expected_revision, scope)
        context = self._contexts.get(current.context_id, local_principal_id=local_principal_id)
        require_local_node_context(current, context)
        self._active_context(context, expected_context_revision)
        if not current.vault_confirmed:
            raise LocalNodeBindingError("Node vault custody has not been confirmed.")
        owner.require_verified(current, node_id=node_id, node_revision=node_revision, scope=scope)
        if (current.state, current.context_revision, current.node_id, current.node_revision) == (
            "active",
            context.revision,
            node_id,
            node_revision,
        ):
            return current
        return self._write(
            current,
            LOCAL_NODE_PROVED,
            actor_id,
            scope,
            state="active",
            node_id=node_id,
            node_revision=node_revision,
            context_revision=context.revision,
        )

    @staticmethod
    def _active_context(context, expected_revision):
        if (
            context is None
            or context.state != "active"
            or type(expected_revision) is not int
            or context.revision != expected_revision
        ):
            raise LocalNodeBindingError("Managed context admission changed.")

    def _current(self, binding_id, local_principal_id, expected_revision, scope):
        self._transactions.require_active(scope)
        value = self._nodes.get(binding_id, local_principal_id=local_principal_id)
        if (
            value is None
            or type(expected_revision) is not int
            or value.revision != expected_revision
        ):
            raise LocalNodeBindingError("Local node custody revision changed.")
        return value

    def _write(self, current, event_type, actor_id, scope, **changes):
        updated = replace(current, revision=current.revision + 1, **changes)
        require_local_node_transition(current, updated, event_type)
        event = self._events.append(
            event_type=event_type,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=updated.payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._nodes.update(
            updated, expected_revision=current.revision, event_type=event_type, scope=scope
        )
        return updated
