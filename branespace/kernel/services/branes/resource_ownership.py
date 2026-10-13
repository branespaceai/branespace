"""Publish one immutable initial private-resource ownership fact and projection."""

from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.governance.resource_ownership import ResourceOwnershipStore
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.service import BraneRegistryService


def record_resource_ownership(
    *,
    registry: BraneRegistryService,
    ownership: ResourceOwnershipStore,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    resource_id: str,
    actor_id: str | None,
) -> ResourceOwnership:
    ownership.require_private_scope(principal_scope)
    relation = registry.create_relation_in_current_transaction(
        scope=transaction_scope,
        relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
        participants=(
            RelationParticipant("resource", RelationTargetType.BRANE, resource_id, 1),
            RelationParticipant("owner", RelationTargetType.BRANE, principal_scope.principal_id, 2),
            RelationParticipant(
                "space", RelationTargetType.BRANE, principal_scope.private_space_id, 3
            ),
        ),
        actor_id=actor_id,
    )
    record = ResourceOwnership(
        resource_id=resource_id,
        principal_id=principal_scope.principal_id,
        private_space_id=principal_scope.private_space_id,
        ownership_relation_id=relation.id,
        source_event_id=relation.source_event_id,
    )
    ownership.create(record, scope=transaction_scope)
    return record
