"""Event-backed gateway choices using existing brane and relation projections."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

from psycopg import Error
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.agent_custody.graph_sets.selections import (
    _publish_selection,
    _rebuild_selection,
    read_selection_from_lineage,
    read_selection_snapshot,
    replay_selection_rows,
    require_current_selection_connection,
    require_selection_brane,
    require_selection_connection_event,
    require_server_selection_relation,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.data_layer.postgresql.governance.connections.store import PostgreSQLConnectionStore
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENTS,
    REMOTE_CLIENT_SELECTION_RELATION,
    remote_client_selection_event,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionConflict as RemoteClientSelectionConflict,
)
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionPersistenceError as RemoteClientSelectionPersistenceError,
)


class PostgreSQLRemoteClientSelectionStore:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("remote_client_selection_transaction_invalid")
        self._connection, self._transactions = connection, transactions
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)
        self._relations = PostgreSQLRelationStore(connection, transactions)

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
            dialect="postgresql",
            implementations=_GRAPH_READERS,
        )
        if selected is not NotImplemented:
            return selected
        return read_selection_from_lineage(self, selection_id)

    def connection_event_id(self, revision):
        row = self._connection.execute(
            "SELECT id FROM events WHERE sequence = %s", (revision,)
        ).fetchone()
        if row is None:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_connection_missing"
            )
        return row["id"]

    def compare_and_set(self, *, scope, expected, replacement):
        with self._mutation(scope):
            kind, payload = remote_client_selection_event(expected, replacement)
            return _publish_selection(self, expected, replacement, kind, payload)

    def rebuild(self, *, scope, selection_id):
        require_correlation_id(selection_id)
        with self._mutation(scope):
            return _rebuild_selection(self, selection_id)

    def _lineage(self, identity):
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (%s, %s)
               AND (payload_json::jsonb ->> 'selection_id') COLLATE "C" = %s ORDER BY sequence""",
            (*REMOTE_CLIENT_SELECTION_EVENTS, identity),
        )
        return replay_selection_rows(self, identity, rows, _event)

    def _require_current_connection(self, record):
        value = record.payload
        connection, revision = PostgreSQLConnectionStore(
            self._connection, self._transactions
        ).get_active_with_event_revision(value["connection_id"])
        require_current_selection_connection(self, value, connection, revision)

    def _require_connection_event(self, record, *, before_sequence, event=...):
        value = record.payload
        if event is ...:
            event = self._events.get_event(value["connection_event_id"])
        require_selection_connection_event(value, event, before_sequence=before_sequence)

    @staticmethod
    def _require_brane(brane, first):
        require_selection_brane(brane, first)

    _require_relation = require_server_selection_relation

    def _write_relation(self, record, event_id):
        existing = self._relations.get_relation(record.relation_id)
        if existing is not None and existing.relation_type != REMOTE_CLIENT_SELECTION_RELATION:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_relation_identity_conflict"
            )
        self._connection.execute("DELETE FROM relations WHERE id = %s", (record.relation_id,))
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
        except Error, ValueError, TypeError, KeyError, AttributeError:
            raise RemoteClientSelectionPersistenceError(
                "remote_client_selection_persistence_unavailable"
            ) from None

    @contextmanager
    def _read_snapshot(self):
        with (
            self._boundary(),
            (
                postgresql_read_snapshot(self._connection)
                if self._connection.info.transaction_status == TransactionStatus.IDLE
                else nullcontext()
            ),
        ):
            yield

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
                    from branespace.data_layer.postgresql.transactions.unit_of_work import (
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
    PostgreSQLRemoteClientSelectionStore,
    PostgreSQLEventStore,
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
