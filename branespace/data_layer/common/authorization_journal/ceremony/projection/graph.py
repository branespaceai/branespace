"""Exact current ceremony graph proof and creation-only graph publication.

Current evidence selects deterministic identities. Historical touching relations
remain the explicit audit's concern and never enlarge this current proof.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from json import loads
from uuid import UUID, uuid5

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    REQUEST_SCHEMA,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    parse_connection_created_payload,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    EFFECT_OPERATION_RELATION,
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.custody_events import (
    CUSTODY_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID,
    OAUTH_AUTHORIZATION_RELATION,
    OAUTH_OPERATION_RECORD_SCHEMA_ID,
    OAUTH_OPERATION_RELATION,
)

_BIND_BATCH = 800


@dataclass(frozen=True)
class _Brane:
    schema: str
    event: object


@dataclass(frozen=True)
class _Relation:
    schema: str
    event: object
    participants: tuple


def _put(destination, key, value):
    if key in destination and destination[key] != value:
        raise AuthorizationCeremonyUnavailable
    destination[key] = value


def _coordinates(state, *, connection_event_id=None, authorization_relation=False):
    """Derive exact graph expectations only from validated canonical records."""
    branes, relations = {}, {}
    if state is None or state.authorization_event is None:
        return branes, relations
    initial = state.authorization_event.payload["operation_record"]
    auth = initial["authorization_id"]

    def brane(key, schema, event):
        _put(branes, key, _Brane(schema, event))

    def relation(key, schema, event, first, second):
        _put(
            relations,
            str(uuid5(UUID(key), schema)),
            _Relation(schema, event, (first, second)),
        )

    def participant(role, key, position, kind=RelationTargetType.BRANE):
        return RelationParticipant(role, kind, key, position)

    brane(auth, OAUTH_AUTHORIZATION_RECORD_SCHEMA_ID, state.authorization_event)
    if authorization_relation:
        if connection_event_id is None:
            raise AuthorizationCeremonyUnavailable
        relation(
            auth,
            OAUTH_AUTHORIZATION_RELATION,
            state.authorization_event,
            participant("authorization", auth, 1),
            participant("connection", connection_event_id, 2, RelationTargetType.EVENT),
        )
    for key, operation in state.operations.items():
        event = state.reservations[key]
        if operation.record.payload["authorization_id"] != auth:
            raise AuthorizationCeremonyUnavailable
        brane(key, OAUTH_OPERATION_RECORD_SCHEMA_ID, event)
        relation(
            key,
            OAUTH_OPERATION_RELATION,
            event,
            participant("operation", key, 1),
            participant("authorization", auth, 2),
        )
    for key, approval in state.approvals.items():
        brane(key, approval.payload["schema_id"], state.preparations[key])
    for key, effect in state.effects[0].items():
        event = state.effects[1][key]
        brane(key, INVOCATION_SCHEMA_ID, event)
        relation(
            key,
            EFFECT_OPERATION_RELATION,
            event,
            participant("effect", key, 1),
            participant("operation", effect.record.payload["operation_id"], 2),
        )
    for key in state.custody[0]:
        brane(key, CUSTODY_SCHEMA_ID, state.custody[1][key])
    for key, disconnect in state.disconnects[0].items():
        subject = disconnect.request["subject_id"]
        event = state.disconnects[1][key]
        brane(subject, REQUEST_SCHEMA, event)
        relation(
            subject,
            f"{REQUEST_SCHEMA}.authorization",
            event,
            participant("request", subject, 1),
            participant("authorization", auth, 2),
        )
    return branes, relations


class CurrentCeremonyGraph:
    def __init__(self, journal, *, read, bind, dialect):
        self._journal, self._read, self._bind, self._dialect = journal, read, bind, dialect

    def _bounded(self, statement, maximum):
        if self._dialect == "sqlserver":
            return statement.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        if self._dialect == "oracle":
            return statement + f" FETCH FIRST {maximum} ROWS ONLY"
        return statement + f" LIMIT {maximum}"

    def _connection_creation(self, state, rows=None):
        value = state.authorization_event.payload["operation_record"]
        if rows is None:
            statement = (
                "SELECT id,sequence,event_type,source,payload_json FROM events WHERE oauth_connection_id="
                + self._bind("connection_id")
                + " AND event_type='"
                + CONNECTION_CREATED_EVENT_TYPE
                + "' ORDER BY sequence"
            )
            rows = self._read(
                self._bounded(statement, 2), {"connection_id": value["connection_id"]}, 2
            )
        if len(rows) != 1:
            raise AuthorizationCeremonyUnavailable
        row = rows[0]
        if (
            (row["event_type"], row["source"])
            != (CONNECTION_CREATED_EVENT_TYPE, CONNECTION_EVENT_SOURCE)
            or row["sequence"] >= state.authorization_event.sequence
            or parse_connection_created_payload(
                loads(row["payload_json"], object_pairs_hook=json_object_without_duplicate_keys)
            )["connection_id"]
            != value["connection_id"]
        ):
            raise AuthorizationCeremonyUnavailable
        return row["id"]

    def _selected(self, table, column, keys, columns, *, per_key=1):
        result = []
        keys = tuple(sorted(keys))
        for offset in range(0, len(keys), _BIND_BATCH):
            selected = keys[offset : offset + _BIND_BATCH]
            parameters = {f"key_{index}": key for index, key in enumerate(selected)}
            statement = (
                "SELECT "
                + columns
                + " FROM "
                + table
                + " WHERE "
                + column
                + " IN ("
                + ",".join(self._bind(name) for name in parameters)
                + ")"
            )
            maximum = len(selected) * per_key + 1
            rows = self._read(self._bounded(statement, maximum), parameters, maximum)
            if len(rows) >= maximum:
                raise AuthorizationCeremonyUnavailable
            result.extend(rows)
        return result

    def validate(self, state, facts=None):
        """Validate acquired graph facts; supplied facts cause no database access."""
        if facts is not None and set(facts) != {
            "connection_events",
            "branes",
            "relations",
            "participants",
            "adjacency",
        }:
            raise AuthorizationCeremonyUnavailable
        if state is None or state.authorization_event is None:
            return
        branes, relations = _coordinates(
            state,
            connection_event_id=self._connection_creation(
                state, None if facts is None else facts["connection_events"]
            ),
            authorization_relation=True,
        )
        rows = (
            self._selected("branes", "id", branes, "id,brane_type,source_event_id,created_at")
            if facts is None
            else facts["branes"]
        )
        actual_branes = {row["id"]: row for row in rows}
        if len(actual_branes) != len(rows) or set(actual_branes) != set(branes):
            raise AuthorizationCeremonyUnavailable
        for key, expected in branes.items():
            row = actual_branes[key]
            if (row["brane_type"], row["source_event_id"]) != (expected.schema, expected.event.id):
                raise AuthorizationCeremonyUnavailable
        rows = (
            self._selected("relations", "id", relations, "*")
            if facts is None
            else facts["relations"]
        )
        actual_relations = {row["id"]: row for row in rows}
        if len(actual_relations) != len(rows) or set(actual_relations) != set(relations):
            raise AuthorizationCeremonyUnavailable
        participants = defaultdict(list)
        participant_rows = (
            self._selected(
                "relation_participants",
                "relation_id",
                relations,
                "relation_id,position,role,target_type,target_id",
                per_key=2,
            )
            if facts is None
            else facts["participants"]
        )
        for row in participant_rows:
            if row["relation_id"] not in relations:
                raise AuthorizationCeremonyUnavailable
            participants[row["relation_id"]].append(
                (row["position"], row["role"], row["target_type"], row["target_id"])
            )
        for key, expected in relations.items():
            row = actual_relations[key]
            if (
                row["relation_type"],
                row["source_event_id"],
                row["weight"],
                row["schema_version"],
                tuple(sorted(participants[key])),
            ) != (
                expected.schema,
                expected.event.id,
                1.0,
                1,
                tuple(
                    (p.position, p.role, p.target_type.value, p.target_id)
                    for p in expected.participants
                ),
            ):
                raise AuthorizationCeremonyUnavailable
        if self._dialect == "sqlite":
            self._validate_adjacency(
                relations, actual_relations, None if facts is None else facts["adjacency"]
            )
        elif facts is not None and facts["adjacency"]:
            raise AuthorizationCeremonyUnavailable

    def _validate_adjacency(self, relations, actual_relations, rows=None):
        actual = defaultdict(list)
        if rows is None:
            rows = self._selected("relation_adjacency", "relation_id", relations, "*", per_key=2)
        for row in rows:
            if row["relation_id"] not in relations:
                raise AuthorizationCeremonyUnavailable
            actual[row["relation_id"]].append(
                tuple(
                    row[name]
                    for name in (
                        "anchor_target_type",
                        "anchor_target_id",
                        "relation_type",
                        "source_event_sequence",
                        "relation_id",
                        "peer_role",
                        "peer_target_type",
                        "peer_target_id",
                        "relation_created_at",
                        "source_event_id",
                    )
                )
            )
        for key, relation in relations.items():
            expected = sorted(
                (
                    a.target_type.value,
                    a.target_id,
                    relation.schema,
                    relation.event.sequence,
                    key,
                    b.role,
                    b.target_type.value,
                    b.target_id,
                    actual_relations[key]["created_at"],
                    relation.event.id,
                )
                for a, b in (relation.participants, relation.participants[::-1])
            )
            if sorted(actual[key]) != expected:
                raise AuthorizationCeremonyUnavailable

    def introduce(self, before_state, after_state):
        """Insert only newly introduced identities; existing parents are never repaired."""
        creating = before_state is None or before_state.authorization_event is None
        connection_event_id = self._connection_creation(after_state) if creating else None
        before_branes, before_relations = _coordinates(before_state)
        after_branes, after_relations = _coordinates(
            after_state,
            connection_event_id=connection_event_id,
            authorization_relation=creating,
        )
        for old, new in ((before_branes, after_branes), (before_relations, after_relations)):
            if any(key not in new or new[key] != value for key, value in old.items()):
                raise AuthorizationCeremonyUnavailable
        graph = self._journal._graph
        for key in after_branes.keys() - before_branes.keys():
            expected = after_branes[key]
            graph._branes.create_brane(
                brane_id=key,
                brane_type=expected.schema,
                source_event_id=expected.event.id,
            )
        for key in after_relations.keys() - before_relations.keys():
            expected = after_relations[key]
            graph._relations.create_relation(
                relation_id=key,
                relation_type=expected.schema,
                participants=expected.participants,
                source_event_id=expected.event.id,
            )
