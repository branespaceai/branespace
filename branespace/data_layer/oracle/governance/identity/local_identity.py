"""Singleton local binding validated against its canonical private identity graph."""

from oracledb import Connection

from branespace.data_layer.common.transactions.fact_readers import read_retained_identity
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.oracle.database.statements import execute
from branespace.data_layer.oracle.governance.identity.current import read_local_identity
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.governance.identity import (
    LOCAL_OPERATOR_BINDING,
    LocalIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class OracleLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        return read_observed_record(
            self, participant="local_identity", key=(), read=self._read_current
        )

    def _read_current(self):
        with self._transactions.coherent_read():
            return read_retained_identity(self, read=lambda: read_local_identity(self._connection))

    def create(self, identity: LocalIdentity, *, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        execute(
            self._connection,
            "INSERT INTO local_identity_bindings "
            "(local_binding, principal_id, private_space_id, ownership_relation_id, source_event_id) "
            "VALUES (:local_binding, :principal_id, :private_space_id, :ownership_relation_id, :source_event_id)",
            {
                "local_binding": LOCAL_OPERATOR_BINDING,
                "principal_id": identity.principal_id,
                "private_space_id": identity.private_space_id,
                "ownership_relation_id": identity.ownership_relation_id,
                "source_event_id": identity.source_event_id,
            },
        )
