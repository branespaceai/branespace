"""Pure exact graph checks for the current OAuth source-input acquisition."""

from collections import defaultdict
from uuid import UUID, uuid5

from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_CONNECTION_RELATION,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)


def validate_input_graph(
    facts,
    *,
    registration,
    registration_event,
    selection,
    selection_event,
    source,
    source_creation,
    source_relation_event,
    dialect,
    invalid,
):
    """Check only exact current identities; no graph store or callback is accepted."""
    registration_id = registration.payload["registration_id"]
    selection_id = selection.payload["selection_id"]
    branes = {
        registration_id: (OAUTH_CLIENT_REGISTRATION_SCHEMA_ID, registration_event.id),
        selection_id: (OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID, selection_event.id),
    }
    relations = {}

    def participant(role, target, position):
        return RelationParticipant(role, RelationTargetType.BRANE, target, position)

    def relation(subject, kind, event, participants):
        key = str(uuid5(UUID(subject), kind))
        relations[key] = (kind, event, participants)

    relation(
        selection_id,
        OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
        selection_event,
        (
            participant("selection", selection_id, 1),
            participant("registration", registration_id, 2),
        ),
    )
    if source is not None:
        source_id = source.source_brane_id
        branes[source_id] = (CUSTOM_REMOTE_SOURCE_SCHEMA_ID, source_creation.id)
        relation(
            registration_id,
            OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
            registration_event,
            (participant("registration", registration_id, 1), participant("source", source_id, 2)),
        )
        relations[source.relation_id] = (
            REMOTE_SOURCE_CONNECTION_RELATION,
            source_relation_event,
            source.relation_participants,
        )
    actual_branes = _indexed(facts["branes"], "id", invalid)
    if set(actual_branes) != set(branes):
        invalid()
    for key, expected in branes.items():
        row = actual_branes[key]
        if (row["brane_type"], row["source_event_id"]) != expected:
            invalid()
    actual_relations = _indexed(facts["relations"], "id", invalid)
    if set(actual_relations) != set(relations):
        invalid()
    participants = defaultdict(list)
    for row in facts["participants"]:
        if row["relation_id"] not in relations:
            invalid()
        participants[row["relation_id"]].append(
            (row["position"], row["role"], row["target_type"], row["target_id"])
        )
    for key, (kind, event, expected) in relations.items():
        row = actual_relations[key]
        if (
            row["relation_type"],
            row["source_event_id"],
            row["weight"],
            row["schema_version"],
            tuple(sorted(participants[key])),
        ) != (
            kind,
            event.id,
            1.0,
            1,
            tuple((p.position, p.role, p.target_type.value, p.target_id) for p in expected),
        ):
            invalid()
    if dialect != "sqlite":
        if facts["adjacency"]:
            invalid()
        return
    adjacency = defaultdict(list)
    names = (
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
    for row in facts["adjacency"]:
        if row["relation_id"] not in relations:
            invalid()
        adjacency[row["relation_id"]].append(tuple(row[name] for name in names))
    for key, (kind, event, pair) in relations.items():
        expected = sorted(
            (
                a.target_type.value,
                a.target_id,
                kind,
                event.sequence,
                key,
                b.role,
                b.target_type.value,
                b.target_id,
                actual_relations[key]["created_at"],
                event.id,
            )
            for a, b in (pair, pair[::-1])
        )
        if sorted(adjacency[key]) != expected:
            invalid()


def _indexed(rows, key, invalid):
    indexed = {}
    for row in rows:
        value = row[key]
        if value in indexed:
            invalid()
        indexed[value] = row
    return indexed
