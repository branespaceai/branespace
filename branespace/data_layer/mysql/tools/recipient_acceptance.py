"""Recipient consent/fence metadata with canonical grant and connection ancestry."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict

from pymysql import Error

from branespace.data_layer.common.authorization_journal.resource.recipient_acceptance import (
    RecipientAcceptanceJournal,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import execute as native_execute
from branespace.data_layer.mysql.database.statements import iter_rows
from branespace.data_layer.mysql.governance.connections.store import MySQLConnectionStore
from branespace.data_layer.mysql.governance.permissions.scoped import (
    MySQLScopedPermissionGrantStore,
)
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
    RECIPIENT_ACCEPTANCE_EVENTS,
    RECIPIENT_ACCEPTANCE_RELATION,
    STATIC_MCP_RECIPIENT_SCHEMA_ID,
    recipient_accepted_event,
    replay_recipient_acceptance,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptanceConflict as RecipientAcceptanceConflict,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptancePersistenceError as RecipientAcceptancePersistenceError,
)


class MySQLRecipientAcceptanceStore(RecipientAcceptanceJournal):
    def __init__(self, connection, *, transactions):
        if type(transactions) is not MySQLUnitOfWork or transactions._connection is not connection:
            raise TypeError("recipient_acceptance_transaction_invalid")
        self._connection, self._transactions = (connection, transactions)
        self._events, self._branes = (
            MySQLEventStore(connection, transactions),
            MySQLBraneStore(connection, transactions),
        )
        self._relations = MySQLRelationStore(connection, transactions)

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
            record, revision = MySQLScopedPermissionGrantStore(
                self._connection, self._transactions
            ).get_current_with_event_revision(**asdict(grant))
            if (
                record is None
                or record.status is not ScopedPermissionGrantStatus.ACTIVE
                or revision != grant_event.sequence
            ):
                raise RecipientAcceptanceConflict("recipient_acceptance_grant_stale")
            event = self._append(RECIPIENT_ACCEPTANCE_EVENTS[0], payload)
            if expected is None:
                self._branes.create_brane(
                    brane_id=replacement.payload["acceptance_id"],
                    brane_type=STATIC_MCP_RECIPIENT_SCHEMA_ID,
                    source_event_id=event.id,
                )
            self._write_relation(replacement, event.id)
            if self.get(replacement.payload["acceptance_id"]) != replacement:
                raise ValueError
            return replacement

    def _lineage(self, identity):
        rows = iter_rows(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type IN (%(1)s, %(2)s) AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.acceptance_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.acceptance_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.acceptance_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.acceptance_id')) COLLATE utf8mb4_0900_bin) END END)) = %(3)s ORDER BY "
                "sequence"
            ),
            (*RECIPIENT_ACCEPTANCE_EVENTS, identity),
        )
        current = first = relation_event = None
        with closing(rows):
            for row in rows:
                event = _event(row)
                if (event.source, event.actor_id) != (
                    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
                    "local.node.operator",
                ):
                    raise ValueError
                payload = parse_bounded_json(row["payload_json"], maximum_bytes=8192)
                current = replay_recipient_acceptance(current, event.event_type, payload)
                if current.payload["acceptance_id"] != identity:
                    raise ValueError
                self._require_connection_event(current, before_sequence=event.sequence)
                if event.event_type == RECIPIENT_ACCEPTANCE_EVENTS[0]:
                    grant_event, _ = self._require_grant_event(
                        current, payload["catalog_grant_event_id"]
                    )
                    if not grant_event.sequence < event.sequence:
                        raise ValueError
                    relation_event = event
                if first is None:
                    first = event
        return (current, first, relation_event)

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = MySQLConnectionStore(
            self._connection, self._transactions
        ).get_active_with_event_revision(value["connection_id"])
        event = self._events.get_event(value["connection_event_id"])
        if (
            revision != value["connection_revision"]
            or event is None
            or event.sequence != revision
            or (connection_binding_digest(connection) != value["connection_binding_digest"])
            or ("bearer_token" not in connection.secret_refs)
        ):
            raise RecipientAcceptanceConflict("recipient_acceptance_connection_stale")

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
