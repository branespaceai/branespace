"""Singleton local binding validated against its canonical private identity graph."""

from psycopg import Connection

from branespace.data_layer.common.transactions.fact_readers import read_retained_identity
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.postgresql.governance.identity.current import read_local_identity
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.identity import (
    LOCAL_OPERATOR_BINDING,
    LocalIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class PostgreSQLLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        return read_observed_record(
            self,
            participant="local_identity",
            key=(),
            read=lambda: read_retained_identity(
                self, read=lambda: read_local_identity(self._connection)
            ),
        )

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
