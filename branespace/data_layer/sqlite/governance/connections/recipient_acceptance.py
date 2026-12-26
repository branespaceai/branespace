"""Recipient consent/fence metadata with canonical grant and connection ancestry."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import asdict

from branespace.data_layer.common.authorization_journal.resource.recipient_acceptance import (
    RecipientAcceptanceJournal,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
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
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptanceConflict as RecipientAcceptanceConflict,
)
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptancePersistenceError as RecipientAcceptancePersistenceError,
)


class SQLiteRecipientAcceptanceStore(RecipientAcceptanceJournal):
    def __init__(self, connection, *, transactions):
        self._connection, self._transactions = connection, transactions
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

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
            record, revision = SQLiteScopedPermissionGrantStore(
                self._connection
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
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (?, ?)
               AND json_extract(payload_json, '$.acceptance_id') = ? ORDER BY sequence""",
            (*RECIPIENT_ACCEPTANCE_EVENTS, identity),
        )
        current = first = relation_event = None
        for row in rows:
            event = event_from_row(row)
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
        return current, first, relation_event

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = SQLiteConnectionStore(
            self._connection
        ).get_active_with_event_revision(value["connection_id"])
        event = self._events.get_event(value["connection_event_id"])
        if (
            revision != value["connection_revision"]
            or event is None
            or event.sequence != revision
            or connection_binding_digest(connection) != value["connection_binding_digest"]
            or "bearer_token" not in connection.secret_refs
        ):
            raise RecipientAcceptanceConflict("recipient_acceptance_connection_stale")

    def _require_relation(self, record, event):
        relation = self._relations.get_relation(record.relation_id)
        related = tuple(
            item
            for item in self._relations.list_relations_for_brane(record.payload["acceptance_id"])
            if item.relation_type == RECIPIENT_ACCEPTANCE_RELATION
        )
        if (
            relation is None
            or related != (relation,)
            or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
                relation.weight,
                relation.schema_version,
            )
            != (RECIPIENT_ACCEPTANCE_RELATION, record.relation_participants, event.id, 1.0, 1)
        ):
            raise ValueError
        expected = sorted(
            (
                a.target_type.value,
                a.target_id,
                relation.relation_type,
                event.sequence,
                relation.id,
                b.role,
                b.target_type.value,
                b.target_id,
                relation.created_at,
                event.id,
            )
            for a, b in (record.relation_participants, record.relation_participants[::-1])
        )
        actual = self._connection.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation.id,)
        ).fetchall()
        if sorted(tuple(row) for row in actual) != expected:
            raise ValueError

    def _write_relation(self, record, event_id):
        relation = self._relations.get_relation(record.relation_id)
        if relation is not None and relation.relation_type != RECIPIENT_ACCEPTANCE_RELATION:
            raise ValueError
        self._connection.execute("DELETE FROM relations WHERE id = ?", (record.relation_id,))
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
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise RecipientAcceptancePersistenceError(
                "recipient_acceptance_persistence_unavailable"
            ) from None

    @contextmanager
    def _read_snapshot(self):
        owns = not self._connection.in_transaction
        with self._boundary():
            try:
                if owns:
                    self._connection.execute("BEGIN")
                yield
            finally:
                if owns and self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary(), repository_write(self, scope):
            self._connection.execute("SAVEPOINT recipient_acceptance_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT recipient_acceptance_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT recipient_acceptance_mutation")
                    self._connection.execute("RELEASE SAVEPOINT recipient_acceptance_mutation")
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "recipient_acceptance_rollback_unknown"
                    ) from None
                raise
