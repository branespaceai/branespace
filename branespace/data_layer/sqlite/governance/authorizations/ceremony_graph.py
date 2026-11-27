"""Rebuildable operation/authorization graph owned by the canonical reservation."""

from __future__ import annotations

import re
import sqlite3
from types import SimpleNamespace
from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_graph_reads import (
    _GraphReadBatch,
    invalidate_graph_batch,
    registration_graph_keys,
)
from branespace.data_layer.sqlite.database._dependency_memo import _ReplayReader
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import (
    SQLiteRelationStore,
    relation_from_rows,
)
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    EFFECT_OPERATION_RELATION,
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID,
    OAUTH_AUTHORIZATION_RELATION,
    OAUTH_OPERATION_RECORD_SCHEMA_ID,
    OAUTH_OPERATION_RELATION,
)


class AuthorizationCeremonyGraphUnavailable(ValueError):
    def __init__(self):
        super().__init__("authorization_ceremony_graph_unavailable")


class AuthorizationCeremonyGraph:
    def __init__(self, database):
        self._db = database
        self._branes, self._relations = SQLiteBraneStore(database), SQLiteRelationStore(database)

    def for_replay(self):
        """One verifier owns only this replay's shared authorization proof."""
        if (
            type(self) is not AuthorizationCeremonyGraph
            or set(vars(self)) != {"_db", "_branes", "_relations"}
            or not all(
                type(store) is expected
                and set(vars(store)) == {"_connection"}
                and store._connection is self._db
                for store, expected in (
                    (self._branes, SQLiteBraneStore),
                    (self._relations, SQLiteRelationStore),
                )
            )
        ):
            return self
        connection = self._db
        if type(connection) is _ReplayReader:
            connection = connection._connection
        if (
            type(native_sqlite_connection(connection)) is not sqlite3.Connection
            or connection.row_factory is not sqlite3.Row
            or connection.text_factory is not str
            or not connection.in_transaction
        ):
            return self
        return _ReplayAuthorizationCeremonyGraph(self._db)

    def operation(self, record, event, authorization_event, *, repair=False):
        value = record.payload
        auth_id, op_id = value["authorization_id"], value["operation_id"]
        self._authorization(value, authorization_event, repair)
        self._brane(op_id, OAUTH_OPERATION_RECORD_SCHEMA_ID, event, repair)
        self._relation(
            op_id,
            OAUTH_OPERATION_RELATION,
            (
                RelationParticipant("operation", RelationTargetType.BRANE, op_id, 1),
                RelationParticipant("authorization", RelationTargetType.BRANE, auth_id, 2),
            ),
            event,
            repair,
        )

    def _authorization(self, value, authorization_event, repair):
        auth_id = value["authorization_id"]
        self._brane(auth_id, OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID, authorization_event, repair)
        rows = self._db.execute(
            "SELECT id, sequence FROM events WHERE event_type = ? AND source = ? "
            "AND json_extract(payload_json, '$.connection_id') = ? ORDER BY sequence LIMIT 2",
            (CONNECTION_CREATED_EVENT_TYPE, CONNECTION_EVENT_SOURCE, value["connection_id"]),
        ).fetchall()
        if len(rows) != 1 or rows[0]["sequence"] >= authorization_event.sequence:
            raise AuthorizationCeremonyGraphUnavailable
        self._relation(
            auth_id,
            OAUTH_AUTHORIZATION_RELATION,
            (
                RelationParticipant("authorization", RelationTargetType.BRANE, auth_id, 1),
                RelationParticipant("connection", RelationTargetType.EVENT, rows[0]["id"], 2),
            ),
            authorization_event,
            repair,
        )

    def approval(self, approval, event, *, repair=False):
        self._brane(approval.payload["approval_id"], approval.payload["schema_id"], event, repair)

    def effect(self, invocation, event, *, repair=False):
        v = invocation.payload
        self._brane(v["effect_id"], INVOCATION_SCHEMA_ID, event, repair)
        self._relation(
            v["effect_id"],
            EFFECT_OPERATION_RELATION,
            (
                RelationParticipant("effect", RelationTargetType.BRANE, v["effect_id"], 1),
                RelationParticipant("operation", RelationTargetType.BRANE, v["operation_id"], 2),
            ),
            event,
            repair,
        )

    def _brane(self, identity, schema, event, repair):
        old = self._branes.get_brane(identity)
        if old is None and repair:
            invalidate_graph_batch(self)
            old = self._branes.create_brane(
                brane_id=identity, brane_type=schema, source_event_id=event.id
            )
        if old is None or (old.brane_type, old.source_event_id) != (schema, event.id):
            raise AuthorizationCeremonyGraphUnavailable

    def _relation(self, identity, schema, participants, event, repair):
        relation_id = str(uuid5(UUID(identity), schema))
        old = self._relations.get_relation(relation_id)
        if not self._relation_matches(old, relation_id, schema, participants, event):
            if not repair:
                raise AuthorizationCeremonyGraphUnavailable
            if old is not None:
                if (old.relation_type, old.source_event_id) != (schema, event.id):
                    raise AuthorizationCeremonyGraphUnavailable
                invalidate_graph_batch(self)
                self._db.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
            invalidate_graph_batch(self)
            old = self._relations.create_relation(
                relation_id=relation_id,
                relation_type=schema,
                participants=participants,
                source_event_id=event.id,
            )
            if not self._relation_matches(old, relation_id, schema, participants, event):
                raise AuthorizationCeremonyGraphUnavailable
        # Inspect every touching relation, including other schemas: malformed
        # foreign relations must not disappear behind a filtered lookup.
        related = tuple(
            r
            for r in self._relations.list_relations_for_brane(identity)
            if r.relation_type == schema
        )
        if related != (old,):
            raise AuthorizationCeremonyGraphUnavailable

    def _relation_matches(self, old, relation_id, schema, participants, event):
        if old is None or (
            old.relation_type,
            old.participants,
            old.source_event_id,
            old.schema_version,
            old.weight,
        ) != (schema, participants, event.id, 1, 1.0):
            return False
        expected = sorted(
            (
                a.target_type.value,
                a.target_id,
                schema,
                event.sequence,
                relation_id,
                b.role,
                b.target_type.value,
                b.target_id,
                old.created_at,
                event.id,
            )
            for a, b in (participants, participants[::-1])
        )
        return sorted(tuple(row) for row in self._adjacency_rows(relation_id)) == expected

    def _adjacency_rows(self, relation_id):
        return self._db.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation_id,)
        ).fetchall()


class _ReplayAuthorizationCeremonyGraph(AuthorizationCeremonyGraph):
    def __init__(self, database):
        super().__init__(database)
        self._authorization_proof = None
        self._batch = None

    def _authorization(self, value, authorization_event, repair):
        proof = (value["authorization_id"], value["connection_id"], authorization_event, repair)
        if self._authorization_proof == proof:
            return
        super()._authorization(value, authorization_event, repair)
        # This verifier is discarded at the end of replay. The first check
        # validates all touching relations; subsequent owned operation repairs
        # add only their separately checked operation relation.
        self._authorization_proof = proof

    def _adjacency_rows(self, relation_id):
        if self._batch is not None and relation_id in self._batch.expected_relations:
            return self._batch.adjacency.get(relation_id, ())
        return super()._adjacency_rows(relation_id)


def _read_graph_rows(database, statement, parameters, limit):
    # The existing exact dependency recorder accepts positional scalar values.
    # Only this private graph compiler supplies these named placeholders.
    values = []

    def bind(match):
        values.append(parameters[match[1]])
        return "?"

    statement = re.sub(r":([a-z][a-z_0-9]*)", bind, statement)
    if limit is not None:
        statement += " LIMIT ?"
        values.append(limit)
    cursor = database.execute(statement, tuple(values))
    try:
        return tuple(dict(row) for row in cursor)
    finally:
        if type(database) is not _ReplayReader:
            cursor.close()


def _batch(graph, branes, anchors, expected):
    return _GraphReadBatch(
        graph,
        branes,
        anchors,
        expected,
        lambda sql, params, limit: _read_graph_rows(graph._db, sql, params, limit),
        relation_from_rows,
        lambda name: ":" + name,
        adjacency=True,
    )


def prefetch_graph(graph, *, branes, relations, repair):
    """Capture complete graph evidence in bounded pages under the existing owner."""
    if type(graph) is not _ReplayAuthorizationCeremonyGraph:
        return
    branes = tuple(sorted(set(branes)))
    anchors = tuple(sorted({identity for identity, _ in relations}))
    expected = tuple(sorted(str(uuid5(UUID(identity), schema)) for identity, schema in relations))
    batch = _batch(graph, branes, anchors, expected)
    batch.load()
    graph._batch = batch
    graph._branes = graph._relations = batch


def read_registration_graph(store, records, identity_field):
    if not all(
        type(participant) is expected and vars(participant) == {"_connection": store._connection}
        for participant, expected in (
            (store._branes, SQLiteBraneStore),
            (store._relations, SQLiteRelationStore),
        )
    ):
        return None
    graph = SimpleNamespace(
        _db=store._connection, _branes=store._branes, _relations=store._relations
    )
    batch = _batch(graph, *registration_graph_keys(store, records, identity_field))
    batch.load()
    return batch
