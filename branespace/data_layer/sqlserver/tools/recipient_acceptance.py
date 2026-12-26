"""Recipient consent/fence metadata with canonical grant and connection ancestry."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict

from pyodbc import Error

from branespace.data_layer.common.authorization_journal.resource.recipient_acceptance import (
    RecipientAcceptanceJournal,
    publish_recipient_acceptance,
    replay_recipient_rows,
    require_recipient_connection,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import execute as native_execute
from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.governance.connections.store import SQLServerConnectionStore
from branespace.data_layer.sqlserver.governance.permissions.scoped import (
    SQLServerScopedPermissionGrantStore,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    RECIPIENT_ACCEPTANCE_RELATION,
    recipient_accepted_event,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptanceConflict as RecipientAcceptanceConflict,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptancePersistenceError as RecipientAcceptancePersistenceError,
)


class SQLServerRecipientAcceptanceStore(RecipientAcceptanceJournal):
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not SQLServerUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("recipient_acceptance_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._events, self._branes = (
            SQLServerEventStore(connection, transactions),
            SQLServerBraneStore(connection, transactions),
        )
        self._relations = SQLServerRelationStore(connection, transactions)

    def accept(
        self,
        *,
        scope,
        expected,
        replacement,
        presenter_origin,
        presenter_decision_proof_digest,
        catalog_grant_event_id,
    ):
        """Metadata participant; host proof/policy and grant share this transaction."""
        with self._mutation(scope):
            payload = recipient_accepted_event(
                expected,
                replacement,
                presenter_origin=presenter_origin,
                presenter_decision_proof_digest=presenter_decision_proof_digest,
                catalog_grant_event_id=catalog_grant_event_id,
            )
            if self.get(replacement.payload["acceptance_id"]) != expected:
                raise RecipientAcceptanceConflict("recipient_acceptance_revision_conflict")
            self._require_current_connection(replacement)
            grant_event, grant = self._require_grant_event(replacement, catalog_grant_event_id)
            record, revision = SQLServerScopedPermissionGrantStore(
                self._connection, self._transactions
            ).get_current_with_event_revision(**asdict(grant))
            return publish_recipient_acceptance(
                self, expected, replacement, payload, grant_event, record, revision
            )

    def _lineage(self, identity):
        rows = iter_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s) AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'acceptance_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'acceptance_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END) = %(3)s ORDER BY sequence"
            ),
            (*RECIPIENT_ACCEPTANCE_EVENTS, identity),
        )
        with closing(rows):
            return replay_recipient_rows(self, identity, rows, _event)

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = SQLServerConnectionStore(
            self._connection, self._transactions
        ).get_active_with_event_revision(value["connection_id"])
        require_recipient_connection(self, value, connection, revision)

    def _write_relation(self, record, event_id):
        relation = self._relations.get_relation(record.relation_id)
        if relation is not None and relation.relation_type != RECIPIENT_ACCEPTANCE_RELATION:
            raise ValueError
        native_execute(
            self._connection, "DELETE FROM relations WHERE id = %(1)s", (record.relation_id,)
        )
        self._relations.create_relation(
            relation_id=record.relation_id,
            relation_type=RECIPIENT_ACCEPTANCE_RELATION,
            participants=record.relation_participants,
            source_event_id=event_id,
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except Error, ValueError, TypeError, KeyError, AttributeError:
            raise RecipientAcceptancePersistenceError(
                "recipient_acceptance_persistence_unavailable"
            ) from None

    @contextmanager
    def _read_snapshot(self):
        with self._boundary(), authority_snapshot(self._connection, self._transactions):
            yield

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary(), repository_write(self, scope), self._transactions.savepoint():
            yield
