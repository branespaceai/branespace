"""Indexed private-resource projections; existence alone is never authority."""

import sqlite3

from branespace.data_layer.sqlite.runtime.exclusions import excluded_conversation_ids
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.identity import (
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import (
    require_brane_fact,
    require_relation_fact,
)


class SQLiteResourceOwnershipStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)
        self._events = SQLiteEventStore(connection)

    def require_private_scope(self, principal_scope: PrincipalScope) -> None:
        creation_sequences = []
        for identity, brane_type in (
            (principal_scope.principal_id, PRINCIPAL_BRANE_TYPE),
            (principal_scope.private_space_id, PRIVATE_SPACE_BRANE_TYPE),
        ):
            brane = self._branes.get_brane(identity)
            event = None if brane is None else self._events.get_event(brane.source_event_id)
            require_brane_fact(brane, event, brane_type=brane_type)
            creation_sequences.append(event.sequence)
        rows = self._connection.execute(
            """
            SELECT r.id FROM relations r
            JOIN relation_participants s ON s.relation_id = r.id
                AND s.role = 'space' AND s.target_type = 'brane' AND s.position = 2
            WHERE r.relation_type = ? AND s.target_id = ? LIMIT 2
            """,
            (
                PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                principal_scope.private_space_id,
            ),
        ).fetchall()
        if len(rows) != 1:
            raise ResourceAuthorityError("Private space ownership is unavailable.")
        relation = self._relations.get_relation(rows[0]["id"])
        event = None if relation is None else self._events.get_event(relation.source_event_id)
        require_relation_fact(
            relation,
            event,
            relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant(
                    "owner", RelationTargetType.BRANE, principal_scope.principal_id, 1
                ),
                RelationParticipant(
                    "space", RelationTargetType.BRANE, principal_scope.private_space_id, 2
                ),
            ),
        )
        if any(sequence >= event.sequence for sequence in creation_sequences):
            raise ResourceAuthorityError("Private space ownership precedes its principal facts.")

    def create(self, ownership: ResourceOwnership, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self.require_private_scope(
            PrincipalScope(ownership.principal_id, ownership.private_space_id)
        )
        self._require_ownership_fact(ownership)
        self._connection.execute(
            """
            INSERT INTO resource_ownerships
                (resource_id, principal_id, private_space_id, ownership_relation_id, source_event_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                ownership.resource_id,
                ownership.principal_id,
                ownership.private_space_id,
                ownership.ownership_relation_id,
                ownership.source_event_id,
            ),
        )

    def restored_exclusions(self):
        return excluded_conversation_ids(self._connection, self._transactions)

    def get_owned(
        self, resource_id: str, principal_scope: PrincipalScope
    ) -> ResourceOwnership | None:
        if resource_id in self.restored_exclusions():
            return None
        row = self._connection.execute(
            """
            SELECT * FROM resource_ownerships
            WHERE resource_id = ? AND principal_id = ? AND private_space_id = ?
            """,
            (resource_id, principal_scope.principal_id, principal_scope.private_space_id),
        ).fetchone()
        if row is None:
            return None
        ownership = ResourceOwnership(**dict(row))
        self._require_ownership_fact(ownership)
        return ownership

    def _require_ownership_fact(self, ownership: ResourceOwnership) -> None:
        relations = self._connection.execute(
            """
            SELECT r.id FROM relations r
            JOIN relation_participants p ON p.relation_id = r.id
                AND p.role = 'resource' AND p.target_type = 'brane'
            WHERE r.relation_type = ? AND p.target_id = ? LIMIT 2
            """,
            (RESOURCE_OWNERSHIP_RELATION_TYPE, ownership.resource_id),
        ).fetchall()
        if len(relations) != 1 or relations[0]["id"] != ownership.ownership_relation_id:
            raise ResourceAuthorityError("Resource ownership is ambiguous or unavailable.")
        resource = self._branes.get_brane(ownership.resource_id)
        event = None if resource is None else self._events.get_event(resource.source_event_id)
        if resource is None:
            raise ResourceAuthorityError("Resource ownership has no canonical resource.")
        require_brane_fact(resource, event, brane_type=resource.brane_type)
        resource_created_sequence = event.sequence
        relation = self._relations.get_relation(ownership.ownership_relation_id)
        event = self._events.get_event(ownership.source_event_id)
        require_relation_fact(
            relation,
            event,
            relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant("resource", RelationTargetType.BRANE, ownership.resource_id, 1),
                RelationParticipant("owner", RelationTargetType.BRANE, ownership.principal_id, 2),
                RelationParticipant(
                    "space", RelationTargetType.BRANE, ownership.private_space_id, 3
                ),
            ),
        )
        if resource_created_sequence >= event.sequence:
            raise ResourceAuthorityError("Resource ownership precedes its creation fact.")
