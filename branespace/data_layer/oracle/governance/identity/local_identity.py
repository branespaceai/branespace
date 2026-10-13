"""Singleton local binding validated against its canonical private identity graph."""

from oracledb import Connection

from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.governance.identity.ownership import (
    OracleResourceOwnershipStore,
)
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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


class OracleLocalIdentityStore:
    def __init__(self, connection: Connection, *, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read(self) -> LocalIdentity | None:
        with self._transactions.coherent_read():
            records = rows(
                self._connection, "SELECT * FROM local_identity_bindings FETCH FIRST 2 ROWS ONLY"
            )
            facts = tuple(
                _event(record)
                for record in rows(
                    self._connection,
                    "SELECT * FROM events WHERE event_type=:kind ORDER BY sequence FETCH FIRST 2 ROWS ONLY",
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
                OracleResourceOwnershipStore(
                    self._connection, transactions=self._transactions
                ).require_private_scope(
                    PrincipalScope(identity.principal_id, identity.private_space_id)
                )
            except ResourceAuthorityError:
                raise LocalIdentityUnavailable("Local identity graph needs repair.") from None
            ownership = OracleRelationStore(self._connection, self._transactions).get_relation(
                identity.ownership_relation_id
            )
            source = (
                None
                if ownership is None
                else OracleEventStore(self._connection, self._transactions).get_event(
                    ownership.source_event_id
                )
            )
            require_local_identity_fact(identity, event, ownership, source)
            return identity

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
