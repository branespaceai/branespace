"""Exact external bindings and event-validated current membership projections."""

from psycopg import Connection

from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLRelationStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import (
    IDENTITY_EVENT_SOURCE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_PROVISIONED,
    MEMBERSHIP_ACTIVATED,
    MEMBERSHIP_REVOKED,
    ExternalIdentityKey,
    ManagedIdentityError,
    ManagedMembership,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import require_relation_fact


class PostgreSQLManagedIdentityStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def get_binding(self, key: ExternalIdentityKey) -> ManagedMembership | None:
        rows = self._connection.execute(
            """SELECT m.*, b.source_event_id AS binding_source_event_id
            FROM managed_identity_bindings b JOIN managed_memberships m
              ON m.context_id = b.context_id AND m.principal_id = b.principal_id
            WHERE b.context_id = %s AND b.issuer = %s AND b.subject = %s LIMIT 2""",
            (key.context_id, key.issuer, key.subject),
        ).fetchall()
        bindings = self._connection.execute(
            """SELECT * FROM events WHERE event_type = %s
            AND (payload_json::jsonb ->> 'context_id') = %s COLLATE "C"
            AND (payload_json::jsonb ->> 'issuer') = %s COLLATE "C"
            AND (payload_json::jsonb ->> 'subject') = %s COLLATE "C"
            ORDER BY sequence LIMIT 2""",
            (MANAGED_PROVISIONED, key.context_id, key.issuer, key.subject),
        ).fetchall()
        if not rows and not bindings:
            return None
        if len(rows) != 1 or len(bindings) != 1:
            raise ManagedIdentityError("Managed identity binding needs repair.")
        row, binding = rows[0], _event(bindings[0])
        membership = ManagedMembership(
            key,
            PrincipalScope(row["principal_id"], row["private_space_id"]),
            row["ownership_relation_id"],
            row["binding_event_id"],
            row["state"],
            row["revision"],
            row["source_event_id"],
        )
        if (
            binding.id != membership.binding_event_id
            or binding.id != row["binding_source_event_id"]
            or binding.source != IDENTITY_EVENT_SOURCE
            or binding.payload != membership.provision_payload()
        ):
            raise ManagedIdentityError("Managed identity binding contradicts its event.")
        latest_row = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (%s, %s, %s)
            AND (payload_json::jsonb ->> 'context_id') = %s COLLATE "C"
            AND (payload_json::jsonb ->> 'principal_id') = %s COLLATE "C"
            ORDER BY sequence DESC LIMIT 1""",
            (
                MANAGED_PROVISIONED,
                MEMBERSHIP_ACTIVATED,
                MEMBERSHIP_REVOKED,
                key.context_id,
                membership.principal_scope.principal_id,
            ),
        ).fetchone()
        latest = None if latest_row is None else _event(latest_row)
        expected_type = (
            MANAGED_PROVISIONED
            if membership.revision == 1
            else MEMBERSHIP_ACTIVATED
            if membership.state == "active"
            else MEMBERSHIP_REVOKED
        )
        expected_payload = (
            membership.provision_payload()
            if membership.revision == 1
            else membership.state_payload()
        )
        if (
            latest is None
            or latest.id != membership.source_event_id
            or latest.source != IDENTITY_EVENT_SOURCE
            or latest.event_type != expected_type
            or latest.payload != expected_payload
            or latest.sequence < binding.sequence
            or (membership.revision == 1 and membership.state != "active")
        ):
            raise ManagedIdentityError("Managed membership contradicts current history.")
        ownership = PostgreSQLResourceOwnershipStore(
            self._connection, transactions=self._transactions
        )
        ownership.require_private_scope(membership.principal_scope)
        relation = PostgreSQLRelationStore(self._connection, self._transactions).get_relation(
            membership.ownership_relation_id
        )
        relation_source = (
            None
            if relation is None
            else PostgreSQLEventStore(self._connection, self._transactions).get_event(
                relation.source_event_id
            )
        )
        require_relation_fact(
            relation,
            relation_source,
            relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            participants=(
                RelationParticipant(
                    "owner", RelationTargetType.BRANE, membership.principal_scope.principal_id, 1
                ),
                RelationParticipant(
                    "space",
                    RelationTargetType.BRANE,
                    membership.principal_scope.private_space_id,
                    2,
                ),
            ),
        )
        if relation_source is None or relation_source.sequence >= binding.sequence:
            raise ManagedIdentityError("Managed identity graph provenance needs repair.")
        return membership

    def create_membership(self, membership: ManagedMembership, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._connection.execute(
            """INSERT INTO managed_memberships
            (context_id, principal_id, private_space_id, ownership_relation_id,
             binding_event_id, state, revision, source_event_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                membership.key.context_id,
                membership.principal_scope.principal_id,
                membership.principal_scope.private_space_id,
                membership.ownership_relation_id,
                membership.binding_event_id,
                membership.state,
                membership.revision,
                membership.source_event_id,
            ),
        )
        self._connection.execute(
            """INSERT INTO managed_identity_bindings
            (context_id, issuer, subject, principal_id, source_event_id) VALUES (%s, %s, %s, %s, %s)""",
            (
                membership.key.context_id,
                membership.key.issuer,
                membership.key.subject,
                membership.principal_scope.principal_id,
                membership.binding_event_id,
            ),
        )

    def set_membership(
        self, membership: ManagedMembership, *, expected_revision: int, scope: TransactionScope
    ) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        changed = self._connection.execute(
            """UPDATE managed_memberships SET state = %s, revision = %s, source_event_id = %s
            WHERE context_id = %s AND principal_id = %s AND revision = %s""",
            (
                membership.state,
                membership.revision,
                membership.source_event_id,
                membership.key.context_id,
                membership.principal_scope.principal_id,
                expected_revision,
            ),
        ).rowcount
        if changed != 1:
            raise ManagedIdentityError("Managed membership revision changed.")
