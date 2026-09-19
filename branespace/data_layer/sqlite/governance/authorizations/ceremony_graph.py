"""Rebuildable operation/authorization graph owned by the canonical reservation."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from json import dumps
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.database._dependency_memo import _ReplayReader
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore, brane_from_row
from branespace.data_layer.sqlite.substrate.relations.store import (
    SQLiteRelationStore,
    relation_from_rows,
)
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
            type(connection) is not sqlite3.Connection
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
                self._db.execute("DELETE FROM relations WHERE id = ?", (relation_id,))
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


_MAX_GRAPH_KEYS = 4096
_MAX_GRAPH_ROWS = 32768
_MAX_GRAPH_PARAMETER_BYTES = 1024 * 1024


def _graph_parameter(values):
    # json.dumps emits at most twelve ASCII bytes per input character (a non-BMP
    # surrogate pair), plus delimiters. Check before allocating the serialized value.
    if (
        any(type(value) is not str for value in values)
        or 2 + sum(3 + len(value) * (6 if value.isascii() else 12) for value in values)
        > _MAX_GRAPH_PARAMETER_BYTES
    ):
        return None
    return dumps(values, separators=(",", ":"))


def prefetch_graph(graph, *, branes, relations, repair):
    """Capture this final read's complete graph dependencies in four bounded queries.

    Expected IDs are selected even when damaged participants no longer touch their
    owner. Foreign touching relations keep their full participants and original
    lazy DTO validation order. Repairs and customized adapters use ordinary reads.
    """
    if repair or type(graph) is not _ReplayAuthorizationCeremonyGraph:
        return
    branes = tuple(sorted(set(branes)))
    anchors = tuple(sorted({identity for identity, _ in relations}))
    expected = tuple(sorted(str(uuid5(UUID(identity), schema)) for identity, schema in relations))
    if len(branes) + len(anchors) + len(expected) > _MAX_GRAPH_KEYS:
        return
    batch = _GraphReadBatch(graph, branes, anchors, expected)
    if batch.load():
        graph._batch = batch
        graph._branes = graph._relations = batch


class _GraphReadBatch:
    def __init__(self, graph, branes, anchors, expected):
        self._db = graph._db
        self._ordinary_branes, self._ordinary_relations = graph._branes, graph._relations
        self.known_branes, self.anchors = frozenset(branes), frozenset(anchors)
        self.expected_relations = frozenset(expected)
        self._brane_parameter = dumps(branes, separators=(",", ":"))
        self._anchor_parameter = dumps(anchors, separators=(",", ":"))
        self._relation_parameter = dumps(expected, separators=(",", ":"))
        self._relations = {}

    def load(self):
        branes = self._db.execute(
            "SELECT id, brane_type, source_event_id, created_at FROM branes "
            "WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id LIMIT ?",
            (self._brane_parameter, _MAX_GRAPH_ROWS + 1),
        ).fetchall()
        relations = self._db.execute(
            "SELECT id, relation_type, source_event_id, created_at, weight, schema_version "
            "FROM relations WHERE id IN (SELECT value FROM json_each(?) UNION "
            "SELECT relation_id FROM relation_participants WHERE target_type = 'brane' "
            "AND target_id IN (SELECT value FROM json_each(?))) "
            "ORDER BY created_at, id LIMIT ?",
            (self._relation_parameter, self._anchor_parameter, _MAX_GRAPH_ROWS + 1),
        ).fetchall()
        if max(len(branes), len(relations)) > _MAX_GRAPH_ROWS:
            return False
        participant_parameter = _graph_parameter(tuple(row["id"] for row in relations))
        if participant_parameter is None:
            return False
        participants = self._db.execute(
            "SELECT relation_id, position, role, target_type, target_id FROM relation_participants "
            "WHERE relation_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY relation_id, position LIMIT ?",
            (
                participant_parameter,
                _MAX_GRAPH_ROWS + 1,
            ),
        ).fetchall()
        adjacency = self._db.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id IN "
            "(SELECT value FROM json_each(?)) ORDER BY relation_id LIMIT ?",
            (self._relation_parameter, _MAX_GRAPH_ROWS + 1),
        ).fetchall()
        if max(len(participants), len(adjacency)) > _MAX_GRAPH_ROWS:
            return False
        self.branes = {row["id"]: row for row in branes}
        self.relation_rows = {row["id"]: row for row in relations}
        self.participants, self.adjacency, self.touching = (defaultdict(list) for _ in range(3))
        touched = defaultdict(set)
        for row in participants:
            self.participants[row["relation_id"]].append(row)
            if row["target_type"] == "brane" and row["target_id"] in self.anchors:
                touched[row["relation_id"]].add(row["target_id"])
        # This is the same created_at/id ordering as list_relations_for_brane.
        for row in relations:
            for anchor in touched[row["id"]]:
                self.touching[anchor].append(row["id"])
        for row in adjacency:
            self.adjacency[row["relation_id"]].append(row)
        return True

    def get_brane(self, identity):
        if identity not in self.known_branes:
            return self._ordinary_branes.get_brane(identity)
        row = self.branes.get(identity)
        return None if row is None else brane_from_row(row)

    def get_relation(self, identity):
        if identity not in self.expected_relations and identity not in self.relation_rows:
            return self._ordinary_relations.get_relation(identity)
        if identity not in self._relations:
            row = self.relation_rows.get(identity)
            self._relations[identity] = (
                None if row is None else relation_from_rows(row, tuple(self.participants[identity]))
            )
        return self._relations[identity]

    def list_relations_for_brane(self, identity):
        if identity not in self.anchors:
            return self._ordinary_relations.list_relations_for_brane(identity)
        return tuple(self.get_relation(key) for key in self.touching[identity])
