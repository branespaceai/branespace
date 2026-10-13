"""Singleton local binding validated against its canonical private identity graph."""

from psycopg import Connection

from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
    PostgreSQLResourceOwnershipStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLRelationStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
    LOCAL_OPERATOR_BINDING,
    LocalIdentity,
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.identity_facts import require_local_identity_fact


class PostgreSQLLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        rows = self._connection.execute("SELECT * FROM local_identity_bindings LIMIT 2").fetchall()
        facts = tuple(
            _event(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE event_type = %s ORDER BY sequence LIMIT 2",
                (LOCAL_IDENTITY_EVENT_TYPE,),
            ).fetchall()
        )
        if not rows and not facts:
            return None
        if len(rows) != 1 or len(facts) != 1:
            raise LocalIdentityUnavailable("Local identity binding needs repair.")
        row, event = rows[0], facts[0]
        identity = LocalIdentity(
            row["principal_id"],
            row["private_space_id"],
            row["ownership_relation_id"],
            row["source_event_id"],
        )
        if row["local_binding"] != LOCAL_OPERATOR_BINDING:
            raise LocalIdentityUnavailable("Local identity binding is invalid.")
        try:
            PostgreSQLResourceOwnershipStore(
                self._connection, transactions=self._transactions
            ).require_private_scope(
                PrincipalScope(identity.principal_id, identity.private_space_id)
            )
        except ResourceAuthorityError:
            raise LocalIdentityUnavailable("Local identity graph needs repair.") from None
        ownership = PostgreSQLRelationStore(self._connection, self._transactions).get_relation(
            identity.ownership_relation_id
        )
        source = (
            None
            if ownership is None
            else PostgreSQLEventStore(self._connection, self._transactions).get_event(
                ownership.source_event_id
            )
        )
        require_local_identity_fact(identity, event, ownership, source)
        return identity

    def create(self, identity: LocalIdentity, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._connection.execute(
            """INSERT INTO local_identity_bindings
            (local_binding, principal_id, private_space_id, ownership_relation_id, source_event_id)
            VALUES (%s, %s, %s, %s, %s)""",
            (
                LOCAL_OPERATOR_BINDING,
                identity.principal_id,
                identity.private_space_id,
                identity.ownership_relation_id,
                identity.source_event_id,
            ),
        )
