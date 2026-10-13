"""Singleton local binding validated against its canonical private identity graph."""

from pymysql import Connection

from branespace.data_layer.mysql.database.statements import execute, rows
from branespace.data_layer.mysql.governance.identity.ownership import (
    MySQLResourceOwnershipStore,
)
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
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


class MySQLLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: MySQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        with self._transactions.coherent_read():
            records = rows(self._connection, "SELECT * FROM local_identity_bindings LIMIT 2")
            facts = tuple(
                _event(record)
                for record in rows(
                    self._connection,
                    "SELECT * FROM events WHERE event_type=%(kind)s ORDER BY sequence LIMIT 2",
                    {"kind": LOCAL_IDENTITY_EVENT_TYPE},
                )
            )
            if not records and not facts:
                return None
            if len(records) != 1 or len(facts) != 1:
                raise LocalIdentityUnavailable("Local identity binding needs repair.")
            record, event = records[0], facts[0]
            identity = LocalIdentity(
                record["principal_id"],
                record["private_space_id"],
                record["ownership_relation_id"],
                record["source_event_id"],
            )
            if record["local_binding"] != LOCAL_OPERATOR_BINDING:
                raise LocalIdentityUnavailable("Local identity binding is invalid.")
            try:
                MySQLResourceOwnershipStore(
                    self._connection, transactions=self._transactions
                ).require_private_scope(
                    PrincipalScope(identity.principal_id, identity.private_space_id)
                )
            except ResourceAuthorityError:
                raise LocalIdentityUnavailable("Local identity graph needs repair.") from None
            ownership = MySQLRelationStore(self._connection, self._transactions).get_relation(
                identity.ownership_relation_id
            )
            source = (
                None
                if ownership is None
                else MySQLEventStore(self._connection, self._transactions).get_event(
                    ownership.source_event_id
                )
            )
            require_local_identity_fact(identity, event, ownership, source)
            return identity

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
