"""Native operation/authorization graph verification and owned projection repair."""

from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_graph_reads import (
    ReplayGraph,
    invalidate_graph_batch,
    ordinary_graph,
    ordinary_registration_graph,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_graph_reads import (
    prefetch_graph as prefetch_native_graph,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_graph_reads import (
    read_registration_graph as read_native_registration_graph,
)
from branespace.data_layer.mysql.database.statements import execute as native_execute
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.relations import MySQLRelationStore, _relation
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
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


class MySQLAuthorizationCeremonyGraph:
    def __init__(self, database, transactions):
        self._db, self._transactions = database, transactions
        self._branes = MySQLBraneStore(database, transactions)
        self._relations = MySQLRelationStore(database, transactions)

    def for_replay(self):
        if ordinary_graph(
            self, MySQLAuthorizationCeremonyGraph, MySQLBraneStore, MySQLRelationStore
        ):
            self._transactions.require_readable(self._db)
            return _ReplayMySQLAuthorizationCeremonyGraph(self._db, self._transactions)
        return self

    @staticmethod
    def _relation_matches(old, relation_id, schema, participants, event):
        return old is not None and (
            old.relation_type,
            old.participants,
            old.source_event_id,
            old.schema_version,
            old.weight,
        ) == (schema, participants, event.id, 1, 1.0)

    def operation(self, record, event, authorization_event, *, repair=False):
        value = record.payload
        auth_id, op_id = (value["authorization_id"], value["operation_id"])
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
        rows = native_rows(
            self._db,
            (
                "SELECT id, sequence FROM events WHERE event_type = %(1)s AND source = "
                "%(2)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.connection_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.connection_id')) COLLATE utf8mb4_0900_bin) END END)) = %(3)s ORDER BY "
                "sequence LIMIT 2"
            ),
            (CONNECTION_CREATED_EVENT_TYPE, CONNECTION_EVENT_SOURCE, value["connection_id"]),
        )
        if len(rows) != 1 or rows[0]["sequence"] >= authorization_event.sequence:
            raise AuthorizationCeremonyUnavailable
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
            raise AuthorizationCeremonyUnavailable

    def _relation(self, identity, schema, participants, event, repair):
        relation_id = str(uuid5(UUID(identity), schema))
        old = self._relations.get_relation(relation_id)
        if not self._relation_matches(old, relation_id, schema, participants, event):
            if not repair:
                raise AuthorizationCeremonyUnavailable
            if old is not None:
                if (old.relation_type, old.source_event_id) != (schema, event.id):
                    raise AuthorizationCeremonyUnavailable
                invalidate_graph_batch(self)
                native_execute(self._db, "DELETE FROM relations WHERE id = %(1)s", (relation_id,))
            invalidate_graph_batch(self)
            old = self._relations.create_relation(
                relation_id=relation_id,
                relation_type=schema,
                participants=participants,
                source_event_id=event.id,
            )
            if not self._relation_matches(old, relation_id, schema, participants, event):
                raise AuthorizationCeremonyUnavailable
        related = tuple(
            r
            for r in self._relations.list_relations_for_brane(identity)
            if r.relation_type == schema
        )
        if related != (old,):
            raise AuthorizationCeremonyUnavailable


class _ReplayMySQLAuthorizationCeremonyGraph(ReplayGraph, MySQLAuthorizationCeremonyGraph):
    pass


def prefetch_graph(graph, *, branes, relations, repair):
    prefetch_native_graph(
        graph,
        branes=branes,
        relations=relations,
        repair=repair,
        replay_type=_ReplayMySQLAuthorizationCeremonyGraph,
        read=lambda sql, params, limit: _batch_rows(graph._db, sql, params, limit),
        decode=_relation,
        bind=lambda name: "%(" + name + ")s",
    )


def _batch_rows(database, statement, parameters, limit):
    return native_rows(
        database, statement + " LIMIT %(batch_limit)s", parameters | {"batch_limit": limit}
    )


def read_registration_graph(store, records, identity_field):
    if not ordinary_registration_graph(store, MySQLBraneStore, MySQLRelationStore):
        return None
    return read_native_registration_graph(
        store,
        records,
        identity_field,
        read=lambda sql, params, limit: _batch_rows(store._connection, sql, params, limit),
        decode=_relation,
        bind=lambda name: "%(" + name + ")s",
    )
