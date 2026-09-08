"""Rebuildable operation/authorization graph owned by the canonical reservation."""

from __future__ import annotations

from uuid import UUID, uuid5

from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._metadata_effects import (
    EFFECT_OPERATION_RELATION,
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operations import (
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

    def operation(self, record, event, authorization_event, *, repair=False):
        value = record.payload
        auth_id, op_id = value["authorization_id"], value["operation_id"]
        self._brane(auth_id, OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID, authorization_event, repair)
        self._brane(op_id, OAUTH_OPERATION_RECORD_SCHEMA_ID, event, repair)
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
        if repair:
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
        if old is None or (
            old.relation_type,
            old.participants,
            old.source_event_id,
            old.schema_version,
            old.weight,
        ) != (schema, participants, event.id, 1, 1.0):
            raise AuthorizationCeremonyGraphUnavailable
        related = tuple(
            r
            for r in self._relations.list_relations_for_brane(identity)
            if r.relation_type == schema
        )
        if related != (old,):
            raise AuthorizationCeremonyGraphUnavailable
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
        rows = self._db.execute(
            "SELECT * FROM relation_adjacency WHERE relation_id = ?", (relation_id,)
        ).fetchall()
        if sorted(tuple(row) for row in rows) != expected:
            raise AuthorizationCeremonyGraphUnavailable
