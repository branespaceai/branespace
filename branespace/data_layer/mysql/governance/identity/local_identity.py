"""Singleton local binding validated against its canonical private identity graph."""

from pymysql import Connection

from branespace.data_layer.common.transactions.fact_readers import read_retained_identity
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.mysql.database.statements import execute
from branespace.data_layer.mysql.governance.identity.current import read_local_identity
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.governance.identity import (
    LOCAL_OPERATOR_BINDING,
    LocalIdentity,
    LocalIdentityUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class MySQLLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: MySQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        return read_observed_record(
            self, participant="local_identity", key=(), read=self._read_current
        )

    def _read_current(self):
        try:
            with self._transactions.coherent_read():
                return read_retained_identity(
                    self, read=lambda: read_local_identity(self._connection)
                )
        except KeyError, TypeError, ValueError:
            raise LocalIdentityUnavailable("Local identity graph needs repair.") from None

    def create(self, identity: LocalIdentity, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        execute(
            self._connection,
            (
                "INSERT INTO local_identity_bindings (local_binding, principal_id, "
                "private_space_id, ownership_relation_id, source_event_id) VALUES "
                "(%(local_binding)s, %(principal_id)s, %(private_space_id)s, "
                "%(ownership_relation_id)s, %(source_event_id)s)"
            ),
            {
                "local_binding": LOCAL_OPERATOR_BINDING,
                "principal_id": identity.principal_id,
                "private_space_id": identity.private_space_id,
                "ownership_relation_id": identity.ownership_relation_id,
                "source_event_id": identity.source_event_id,
            },
        )
