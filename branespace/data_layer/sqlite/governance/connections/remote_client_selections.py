"""Event-backed gateway choices using existing brane and relation projections."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from branespace.data_layer.common.agent_custody.graph_sets.selections import read_selection_snapshot
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
    REMOTE_CLIENT_SELECTION_EVENTS,
    REMOTE_CLIENT_SELECTION_RELATION,
    REMOTE_CLIENT_SELECTION_SCHEMA_ID,
    remote_client_selection_event,
    replay_remote_client_selection,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionConflict as RemoteClientSelectionConflict,
)
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionPersistenceError as RemoteClientSelectionPersistenceError,
)


class SQLiteRemoteClientSelectionStore:
    def __init__(self, connection, *, transactions):
        self._connection, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def get(self, selection_id):
        require_correlation_id(selection_id)
        with self._read_snapshot():
            return read_graph_observation(
                self,
                selection_id,
                lambda: self._get_snapshot(selection_id),
                participant="remote_client_selections",
                implementations=_GRAPH_READERS,
            )

    def _get_snapshot(self, selection_id):
        selected = read_selection_snapshot(
            self,
            selection_id,
            dialect="sqlite",
            implementations=_GRAPH_READERS,
        )
        if selected is not NotImplemented:
            return selected
        current, first, relation_event = self._lineage(selection_id)
        brane = self._branes.get_brane(selection_id)
        if current is None:
            if brane is not None:
                raise RemoteClientSelectionPersistenceError(
                    "remote_client_selection_lineage_missing"
                )
            return None
        self._require_brane(brane, first)
        self._require_relation(current, relation_event)
        return current

    def connection_event_id(self, revision):
        row = self._connection.execute(
            "SELECT id FROM events WHERE sequence = ?", (revision,)
        ).fetchone()
        if row is None:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_connection_missing"
            )
        return row["id"]

    def compare_and_set(self, *, scope, expected, replacement):
        with self._mutation(scope):
            kind, payload = remote_client_selection_event(expected, replacement)
            identity = replacement.payload["selection_id"]
            if self.get(identity) != expected:
                raise RemoteClientSelectionConflict("remote_client_selection_revision_conflict")
            if replacement.payload["state"] == "selected":
                self._require_current_connection(replacement)
            event = self._events.append(
                event_type=kind,
                source=REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            if expected is None:
                self._branes.create_brane(
                    brane_id=identity,
                    brane_type=REMOTE_CLIENT_SELECTION_SCHEMA_ID,
                    source_event_id=event.id,
                )
            if replacement.payload["state"] == "selected":
                self._write_relation(replacement, event.id)
            if self.get(identity) != replacement:
                raise RemoteClientSelectionPersistenceError(
                    "remote_client_selection_readback_unavailable"
                )
            return replacement

    def rebuild(self, *, scope, selection_id):
        require_correlation_id(selection_id)
        with self._mutation(scope):
            record, first, relation_event = self._lineage(selection_id)
            if record is None:
                raise RemoteClientSelectionPersistenceError(
                    "remote_client_selection_lineage_missing"
                )
            brane = self._branes.get_brane(selection_id)
            if brane is None:
                self._branes.create_brane(
                    brane_id=selection_id,
                    brane_type=REMOTE_CLIENT_SELECTION_SCHEMA_ID,
                    source_event_id=first.id,
                )
            else:
                self._require_brane(brane, first)
            self._write_relation(record, relation_event)
            if self.get(selection_id) != record:
                raise RemoteClientSelectionPersistenceError(
                    "remote_client_selection_readback_unavailable"
                )
            return record

    def _lineage(self, identity):
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (?, ?)
               AND json_extract(payload_json, '$.selection_id') = ? ORDER BY sequence""",
            (*REMOTE_CLIENT_SELECTION_EVENTS, identity),
        )
        current = first = relation_event = None
        for row in rows:
            event = event_from_row(row)
            if (event.source, event.actor_id) != (
                REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
                "local.node.operator",
            ):
                raise ValueError
            current = replay_remote_client_selection(
                current,
                event.event_type,
                parse_bounded_json(row["payload_json"], maximum_bytes=65_536),
            )
            if current.payload["selection_id"] != identity:
                raise ValueError
            self._require_connection_event(current, before_sequence=event.sequence)
            if first is None:
                first = event
            if event.event_type == REMOTE_CLIENT_SELECTION_EVENTS[0]:
                relation_event = event.id
        return current, first, relation_event

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = SQLiteConnectionStore(
            self._connection
        ).get_active_with_event_revision(value["connection_id"])
        source = value["source_binding"]
        if (
            revision != value["connection_revision"]
            or connection_binding_digest(connection) != value["connection_binding_digest"]
            or connection.connection_type_id != source["connection_type_id"]
            or connection.connection_type_digest != source["connection_type_declaration_digest"]
            or self.connection_event_id(revision) != value["connection_event_id"]
        ):
            raise RemoteClientSelectionConflict("remote_client_selection_connection_stale")

    def _require_connection_event(self, record, *, before_sequence, event=...):
        value = record.payload
        if event is ...:
            event = self._events.get_event(value["connection_event_id"])
        if (
            event is None
            or event.source != CONNECTION_EVENT_SOURCE
            or not event.sequence < before_sequence
        ):
            raise ValueError
        parser = {
            CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
            CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
        }.get(event.event_type)
        if parser is None:
            raise ValueError
        connection = parser(event.payload)
        source = value["source_binding"]
        if (
            event.sequence != value["connection_revision"]
            or connection["connection_id"] != value["connection_id"]
            or connection["connection_type_id"] != source["connection_type_id"]
            or connection["connection_type_digest"] != source["connection_type_declaration_digest"]
        ):
            raise ValueError

    @staticmethod
    def _require_brane(brane, first):
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            REMOTE_CLIENT_SELECTION_SCHEMA_ID,
            first.id,
        ):
            raise RemoteClientSelectionPersistenceError("remote_client_selection_brane_mismatch")

    def _require_relation(self, record, event_id, *, _graph=None, _adjacency=None):
        if _graph is None:
            relations = tuple(
                r
                for r in self._relations.list_relations_for_brane(record.payload["selection_id"])
                if r.relation_type == REMOTE_CLIENT_SELECTION_RELATION
            )
            relation = self._relations.get_relation(record.relation_id)
        else:
            related, relation, _ = _graph
            relations = tuple(
                item for item in related if item.relation_type == REMOTE_CLIENT_SELECTION_RELATION
            )
        if (
            len(relations) != 1
            or relation is None
            or relations[0] != relation
            or (
                relation.relation_type,
                relation.participants,
                relation.source_event_id,
                relation.weight,
                relation.schema_version,
            )
            != (REMOTE_CLIENT_SELECTION_RELATION, record.relation_participants, event_id, 1.0, 1)
        ):
            raise RemoteClientSelectionPersistenceError("remote_client_selection_relation_mismatch")
        event = self._events.get_event(event_id) if _graph is None else _graph[2]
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
                event_id,
            )
            for a, b in (record.relation_participants, record.relation_participants[::-1])
        )
        actual = (
            _adjacency
            if _adjacency is not None
            else self._connection.execute(
                "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation.id,)
            ).fetchall()
        )
        if sorted(tuple(row) for row in actual) != expected:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_adjacency_mismatch"
            )

    def _write_relation(self, record, event_id):
        existing = self._relations.get_relation(record.relation_id)
        if existing is not None and existing.relation_type != REMOTE_CLIENT_SELECTION_RELATION:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_relation_identity_conflict"
            )
        self._connection.execute("DELETE FROM relations WHERE id = ?", (record.relation_id,))
        self._relations.create_relation(
            relation_id=record.relation_id,
            relation_type=REMOTE_CLIENT_SELECTION_RELATION,
            participants=record.relation_participants,
            source_event_id=event_id,
        )

    @contextmanager
    def _boundary(self):
        try:
            yield
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_persistence_unavailable"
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
        with self._boundary():
            self._connection.execute("SAVEPOINT remote_client_selection_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT remote_client_selection_mutation")
            except BaseException:
                try:
                    self._connection.execute(
                        "ROLLBACK TO SAVEPOINT remote_client_selection_mutation"
                    )
                    self._connection.execute("RELEASE SAVEPOINT remote_client_selection_mutation")
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "remote_client_selection_rollback_unknown"
                    ) from None
                raise


_GRAPH_READERS = graph_reader_implementations(
    SQLiteRemoteClientSelectionStore,
    SQLiteEventStore,
    SQLiteBraneStore,
    SQLiteRelationStore,
)
