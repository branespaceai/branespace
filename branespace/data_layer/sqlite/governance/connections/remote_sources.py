"""Transactional projections of custom MCP sources and their exact connection relation."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from branespace.data_layer.common.authorization_journal.source.current import (
    source_head,
    source_projection,
    validate_source_current,
)
from branespace.data_layer.common.authorization_journal.source.provenance import (
    provenance_readers_match,
)
from branespace.data_layer.common.authorization_journal.source.remote_current import (
    read_prompt_source,
    source_dependencies,
)
from branespace.data_layer.common.authorization_journal.source.remote_graph import (
    read_source_graph,
    source_graph_eligible,
)
from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    parse_connection_created_payload,
    validate_connection_id,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_CONNECTION_RELATION,
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    CustomRemoteSource,
    remote_source_event_payload,
    replay_remote_source_event,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.ports.tools.remote_sources import (
    RemoteSourceCompareAndSetError as RemoteSourceCompareAndSetError,
)
from branespace.kernel.ports.tools.remote_sources import (
    RemoteSourcePersistenceError as RemoteSourcePersistenceError,
)


class SQLiteRemoteSourceStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection = connection
        self._transactions = transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def connection_creation_event_id(self, connection_id: str) -> str:
        with self._read_boundary():
            return self._connection_creation(connection_id).id

    def get(self, source_brane_id: str) -> CustomRemoteSource | None:
        require_correlation_id(source_brane_id)
        return read_prompt_source(
            self,
            source_brane_id,
            lambda: self._read_current(source_brane_id),
            implementations=_GRAPH_READERS,
            dependencies=_SOURCE_DEPENDENCIES,
            dialect="sqlite",
        )

    def _read_current(self, source_brane_id, *, _with_head=False):
        with self._read_boundary():
            if provenance_readers_match(_SOURCE_DEPENDENCIES) and source_graph_eligible(
                self, _GRAPH_READERS
            ):
                return read_source_graph(
                    self,
                    source_brane_id,
                    dialect="sqlite",
                    event=event_from_row,
                    with_head=_with_head,
                )
            if _with_head:
                return NotImplemented
            row = self._connection.execute(
                "SELECT * FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                (source_brane_id,),
            ).fetchone()
            heads = tuple(
                event_from_row(value)
                for value in self._connection.execute(
                    "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                    "FROM events WHERE remote_source_id = ? ORDER BY sequence DESC LIMIT 4",
                    (source_brane_id,),
                ).fetchall()
            )
            current = source_head(heads)
            if current is None:
                if row is not None or self._branes.get_brane(source_brane_id) is not None:
                    raise RemoteSourcePersistenceError("remote_source_lineage_missing")
                return None
            if row is None:
                raise RemoteSourcePersistenceError("remote_source_projection_mismatch")
            first = event_from_row(
                self._connection.execute(
                    "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                    "FROM events WHERE remote_source_id = ? ORDER BY sequence LIMIT 1",
                    (source_brane_id,),
                ).fetchone()
            )
            relation_event = self._events.get_event(row["relation_event_id"])
            current = validate_source_current(
                source_brane_id,
                dict(row),
                heads,
                first,
                relation_event,
                self._connection_creation(current.connection_id),
            )
            self._require_brane(current, first.id)
            self._require_relation(current, relation_event.id)
            return current

    def audit(self, source_brane_id: str) -> CustomRemoteSource | None:
        require_correlation_id(source_brane_id)
        with self._read_boundary():
            current, first, latest, relation_event = self._lineage(source_brane_id)
            row = self._connection.execute(
                "SELECT * FROM agent_tool_remote_sources WHERE source_brane_id = ?",
                (source_brane_id,),
            ).fetchone()
            if current is None:
                if row is not None or self._branes.get_brane(source_brane_id) is not None:
                    raise RemoteSourcePersistenceError("remote_source_lineage_missing")
                return None
            self._require_brane(current, first)
            self._require_relation(current, relation_event, audit=True)
            if row is None or dict(row) != self._projection(current, latest, relation_event):
                raise RemoteSourcePersistenceError("remote_source_projection_mismatch")
            return current

    def list_page(self, *, limit: int, after_source_id: str | None = None):
        """Page canonical source identities and verify every selected projection."""
        with self._read_boundary():
            if type(limit) is not int or not 1 <= limit <= 257:
                raise ValueError
            if after_source_id is not None and (
                type(after_source_id) is not str or not 1 <= len(after_source_id) <= 255
            ):
                raise ValueError
            rows = self._connection.execute(
                """SELECT DISTINCT json_extract(payload_json, '$.source_brane_id') AS identity
                   FROM events WHERE source = ? AND event_type = ?
                   AND (? IS NULL OR json_extract(payload_json, '$.source_brane_id') > ?)
                   ORDER BY identity LIMIT ?""",
                (
                    REMOTE_SOURCE_EVENT_SOURCE,
                    REMOTE_SOURCE_EVENTS[0],
                    after_source_id,
                    after_source_id,
                    limit,
                ),
            ).fetchall()
            sources = tuple(self.get(row["identity"]) for row in rows)
            if any(source is None for source in sources):
                raise ValueError
            return sources

    def create(self, *, scope: TransactionScope, source: CustomRemoteSource) -> CustomRemoteSource:
        with self._mutation(scope):
            event_type, payload = remote_source_event_payload(None, source)
            if self.get(source.source_brane_id) is not None:
                raise RemoteSourceCompareAndSetError("remote_source_identity_reused")
            self._require_active_connection(source)
            event = self._events.append(
                event_type=event_type,
                source=REMOTE_SOURCE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self._branes.create_brane(
                brane_id=source.source_brane_id,
                brane_type=CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
                source_event_id=event.id,
            )
            self._write_relation(source, event.id)
            self._write_projection(source, event.id)
            return self._readback(source)

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: CustomRemoteSource,
        replacement: CustomRemoteSource,
    ) -> CustomRemoteSource:
        with self._mutation(scope):
            event_type, payload = remote_source_event_payload(expected, replacement)
            if self.get(expected.source_brane_id) != expected:
                raise RemoteSourceCompareAndSetError("remote_source_compare_and_set_lost")
            if replacement.state == "active":
                self._require_active_connection(replacement)
            event = self._events.append(
                event_type=event_type,
                source=REMOTE_SOURCE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            if replacement.relation_digest != expected.relation_digest:
                self._write_relation(replacement, event.id)
            self._write_projection(replacement, event.id)
            return self._readback(replacement)

    def rebuild(self, *, scope: TransactionScope, source_brane_id: str) -> CustomRemoteSource:
        require_correlation_id(source_brane_id)
        with self._mutation(scope):
            current, first, latest, relation_event = self._lineage(source_brane_id)
            if current is None:
                raise RemoteSourcePersistenceError("remote_source_lineage_missing")
            if self._branes.get_brane(source_brane_id) is None:
                self._branes.create_brane(
                    brane_id=source_brane_id,
                    brane_type=CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
                    source_event_id=first,
                )
            else:
                self._require_brane(current, first)
            self._write_relation(current, relation_event)
            self._write_projection(current, latest)
            self._require_relation(current, relation_event, audit=True)
            return self._readback(current)

    def _lineage(self, source_brane_id):
        cursor = self._connection.execute(
            """SELECT * FROM events WHERE source = ? AND event_type IN (?, ?, ?, ?)
               AND json_extract(payload_json, '$.source_brane_id') = ? ORDER BY sequence""",
            (REMOTE_SOURCE_EVENT_SOURCE, *REMOTE_SOURCE_EVENTS, source_brane_id),
        )
        current = first = latest = relation_event = None
        for row in cursor:
            event = event_from_row(row)
            if event.actor_id != "local.node.operator":
                raise RemoteSourcePersistenceError("remote_source_lineage_invalid")
            replacement = replay_remote_source_event(
                current,
                event.event_type,
                parse_bounded_json(row["payload_json"], maximum_bytes=16_384),
            )
            if replacement.source_brane_id != source_brane_id:
                raise RemoteSourcePersistenceError("remote_source_lineage_invalid")
            connection_event = self._connection_creation(replacement.connection_id)
            if (
                connection_event.id != replacement.connection_created_event_id
                or connection_event.sequence >= event.sequence
            ):
                raise RemoteSourcePersistenceError("remote_source_connection_lineage_invalid")
            if current is None or current.relation_digest != replacement.relation_digest:
                relation_event = event.id
            current, latest = replacement, event.id
            if first is None:
                first = event.id
        return current, first, latest, relation_event

    def _connection_creation(self, connection_id, *, _rows=None):
        validate_connection_id(connection_id)
        rows = _rows
        if rows is None:
            rows = self._connection.execute(
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE oauth_connection_id = ? AND event_type = ? "
                "ORDER BY sequence LIMIT 2",
                (connection_id, CONNECTION_CREATED_EVENT_TYPE),
            ).fetchall()
        if len(rows) != 1:
            raise RemoteSourcePersistenceError("remote_source_connection_lineage_invalid")
        event = event_from_row(rows[0])
        if (
            event.source != CONNECTION_EVENT_SOURCE
            or parse_connection_created_payload(event.payload)["connection_id"] != connection_id
        ):
            raise RemoteSourcePersistenceError("remote_source_connection_lineage_invalid")
        return event

    def _require_active_connection(self, source):
        connection, _ = SQLiteConnectionStore(self._connection).get_active_with_event_revision(
            source.connection_id
        )
        if (connection.connection_type_id, connection.connection_type_digest) != (
            source.content.payload["connection_type_id"],
            source.content.payload["connection_type_declaration_digest"],
        ) or self._connection_creation(
            source.connection_id
        ).id != source.connection_created_event_id:
            raise RemoteSourcePersistenceError("remote_source_connection_mismatch")

    def _require_brane(self, source, first, *, _facts=None):
        brane = (
            self._branes.get_brane(source.source_brane_id) if _facts is None else _facts["brane"]
        )
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
            first,
        ):
            raise RemoteSourcePersistenceError("remote_source_brane_mismatch")

    def _require_relation(self, source, event_id, *, audit=False, _facts=None):
        relation = (
            self._relations.get_relation(source.relation_id)
            if _facts is None
            else _facts["relation"]
        )
        if audit:
            relations = tuple(
                r
                for r in self._relations.list_relations_for_brane(source.source_brane_id)
                if r.relation_type == REMOTE_SOURCE_CONNECTION_RELATION
            )
            if relations != (relation,):
                raise RemoteSourcePersistenceError("remote_source_relation_mismatch")
        if relation is None or (
            relation.relation_type,
            relation.participants,
            relation.source_event_id,
            relation.weight,
            relation.schema_version,
        ) != (REMOTE_SOURCE_CONNECTION_RELATION, source.relation_participants, event_id, 1.0, 1):
            raise RemoteSourcePersistenceError("remote_source_relation_mismatch")
        event = self._events.get_event(event_id) if _facts is None else _facts["relation_event"]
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
            for a, b in (source.relation_participants, source.relation_participants[::-1])
        )
        actual = (
            _facts["adjacency"]
            if _facts is not None
            else self._connection.execute(
                "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation.id,)
            ).fetchall()
        )
        if sorted(tuple(row) for row in actual) != expected:
            raise RemoteSourcePersistenceError("remote_source_relation_adjacency_mismatch")

    def _write_relation(self, source, event_id):
        row = self._connection.execute(
            "SELECT relation_type FROM relations WHERE id = ?", (source.relation_id,)
        ).fetchone()
        if row is not None and row["relation_type"] != REMOTE_SOURCE_CONNECTION_RELATION:
            raise RemoteSourcePersistenceError("remote_source_relation_identity_conflict")
        self._connection.execute("DELETE FROM relations WHERE id = ?", (source.relation_id,))
        self._relations.create_relation(
            relation_id=source.relation_id,
            relation_type=REMOTE_SOURCE_CONNECTION_RELATION,
            participants=source.relation_participants,
            source_event_id=event_id,
        )

    @staticmethod
    def _projection(source, event_id, relation_event_id):
        return source_projection(source, event_id, relation_event_id)

    def _write_projection(self, source, event_id):
        relation = self._connection.execute(
            "SELECT source_event_id FROM relations WHERE id = ?",
            (source.relation_id,),
        ).fetchone()
        if relation is None:
            raise RemoteSourcePersistenceError("remote_source_relation_mismatch")
        projection = self._projection(source, event_id, relation["source_event_id"])
        self._connection.execute(
            "DELETE FROM agent_tool_remote_sources WHERE source_brane_id = ?",
            (source.source_brane_id,),
        )
        self._connection.execute(
            """INSERT INTO agent_tool_remote_sources (source_brane_id, revision, state, content_json,
               content_digest, connection_id, connection_created_event_id, source_binding_digest,
               source_event_id, relation_event_id)
               VALUES (:source_brane_id, :revision, :state, :content_json, :content_digest, :connection_id,
               :connection_created_event_id, :source_binding_digest, :source_event_id, :relation_event_id)""",
            projection,
        )

    def _readback(self, source):
        if self.get(source.source_brane_id) != source:
            raise RemoteSourcePersistenceError("remote_source_readback_uncertain")
        return source

    @contextmanager
    def _read_boundary(self):
        try:
            owns_snapshot = not self._connection.in_transaction
            if owns_snapshot:
                self._connection.execute("BEGIN")
            try:
                yield
            finally:
                if owns_snapshot:
                    self._connection.rollback()
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise RemoteSourcePersistenceError("remote_source_persistence_unavailable") from None

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._read_boundary():
            self._connection.execute("SAVEPOINT remote_source_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT remote_source_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT remote_source_mutation")
                    self._connection.execute("RELEASE SAVEPOINT remote_source_mutation")
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "remote_source_rollback_uncertain"
                    ) from None
                raise


_GRAPH_READERS = graph_reader_implementations(
    SQLiteRemoteSourceStore,
    SQLiteEventStore,
    SQLiteBraneStore,
    SQLiteRelationStore,
)

_SOURCE_DEPENDENCIES = source_dependencies(_GRAPH_READERS)
