"""Pure reconstruction of already acquired personal queue lifecycle and link facts."""

import json
from uuid import UUID, uuid5

from branespace.kernel.domain.agents.routing.attempts import (
    RoutingAttemptConflict,
    require_routing_attempt_facts,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_BRANE,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_EVENT_SOURCE,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_FIELDS = tuple(PendingInput.__dataclass_fields__)
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_HEADER = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_MEMBER = ("position", "role", "target_type", "target_id")


def input_relations(rows, links):
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import unpack

    rows = unpack(rows)
    if len(rows) > 6:
        return None
    wanted = {fields["relation_id"] for fields in links}
    members = {}
    for row in rows:
        if row["id"] in wanted:
            members.setdefault(row["id"], []).append(row)
    return {
        key: Relation(
            **{name: items[0][name] for name in _HEADER},
            participants=tuple(
                RelationParticipant(**{name: row[name] for name in _MEMBER})
                for row in sorted(items, key=lambda row: row["position"])
            ),
        )
        for key, items in members.items()
    }


def require_omitted_input(first, rows, decode, session_id):
    """A terminal projection may omit an input only after its entire canonical stream agrees."""
    record = PendingInput(**{field: first["input_" + field] for field in _FIELDS})
    start, end = require_personal_input_facts(
        record, (decode({field: row["fact_" + field] for field in _EVENT}) for row in rows)
    )
    if (
        first["input_latest_event_id"] != end.id
        or record.input_id != first["selector_identity"]
        or record.session_id != session_id
    ):
        raise PendingInputConflict("Personal input inventory is unavailable.")
    return start.sequence, end.sequence


def relation_fields(identity, role, target, event_id, *, routing=False):
    object_target = role.startswith("content:")
    actual_role = "content" if object_target else role
    prefix = "routing_attempt" if routing else "pending_input"
    return dict(
        relation_id=str(uuid5(UUID(identity), role)),
        relation_type="core.conversation." + prefix + "." + actual_role,
        source_event_id=event_id,
        participants=(
            RelationParticipant(
                "routing_attempt" if routing else "input", RelationTargetType.BRANE, identity, 1
            ),
            RelationParticipant(
                actual_role,
                RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                target,
                2,
            ),
        ),
    )


def input_relation_role(source, latest, record, role):
    if (
        source is None
        or source.source != INPUT_SOURCE
        or source.actor_id != "local.node.operator"
        or source.sequence > latest.sequence
        or source.payload.get("session_id") != record.session_id
    ):
        raise PendingInputConflict("Personal input content provenance is unavailable.")
    source_record = PendingInput(**dict(source.payload))
    if role == "turn" and source_record.state not in {"running", "applied"}:
        raise PendingInputConflict("Personal input turn provenance is unavailable.")
    return "content:" + str(source_record.revision) if role == "content" else role


def recovery_owner(event, session_id):
    try:
        participants = event.payload["participants"]
        owner = PrincipalScope(participants[1]["target_id"], participants[2]["target_id"])
        expected = dict(
            relation_id=validate_uuid("relation_id", event.payload["relation_id"]),
            relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
            weight=1.0,
            schema_version=1,
            participants=[
                dict(role=role, target_type="brane", target_id=target, position=index)
                for index, (role, target) in enumerate(
                    (
                        ("resource", session_id),
                        ("owner", owner.principal_id),
                        ("space", owner.private_space_id),
                    ),
                    1,
                )
            ],
        )
        if event.source != RELATION_EVENT_SOURCE or event.payload != freeze_json_like(expected):
            raise ValueError
    except KeyError, IndexError, TypeError, ValueError:
        raise PendingInputConflict("Recovery owner facts are invalid.") from None
    return owner


def decode_input(row, first, rest, decode):
    """Fold a streamed lifecycle once. No store or connection enters the decoder."""
    record = PendingInput(**{field: row["input_" + field] for field in _FIELDS})
    provenance = {}

    def events():
        event = first
        while True:
            for key in ("command_object_id", "turn_id"):
                if (
                    key not in provenance
                    and getattr(record, key) is not None
                    and event.payload.get(key) == getattr(record, key)
                ):
                    provenance[key] = event
            yield event
            value = next(rest, None)
            if value is None:
                break
            event = decode({field: value["fact_" + field] for field in _EVENT})

    first, latest = require_personal_input_facts(record, events())
    if (
        row["input_latest_event_id"] != latest.id
        or row["brane_id"] != record.input_id
        or row["brane_brane_type"] != INPUT_BRANE
        or row["brane_source_event_id"] != first.id
    ):
        raise PendingInputConflict("Personal input graph differs from canonical facts.")
    turn_sequence = None
    expected = [relation_fields(record.input_id, "conversation", record.session_id, first.id)]
    for key, role in (("command_object_id", "content"), ("turn_id", "turn")):
        value = getattr(record, key)
        if value is None:
            continue
        source = provenance.get(key)
        relation_role = input_relation_role(source, latest, record, role)
        expected.append(relation_fields(record.input_id, relation_role, value, source.id))
        if role == "turn":
            turn_sequence = source.sequence
    return record, first.sequence, latest.sequence, expected, turn_sequence


def require_context_turn(turn, run_id, input_ids):
    if (
        turn is None
        or turn.run_id != run_id
        or turn.state != "running"
        or (not 1 <= len(input_ids) <= MAX_PENDING_INPUTS)
        or (len(set(input_ids)) != len(input_ids))
    ):
        raise PendingInputConflict("Personal model update provenance is unavailable.")


def require_context_input(record, turn_id):
    if (
        record is None
        or record.mode != "steer"
        or record.target_turn_id != turn_id
        or (record.turn_id != turn_id)
        or (record.state != "applied")
    ):
        raise PendingInputConflict("Personal model update is not an applied exact-turn input.")


def route_facts(events):
    try:
        return require_routing_attempt_facts(events)
    except TypeError, ValueError, RoutingAttemptConflict:
        raise PendingInputConflict("Personal route lineage is unavailable.") from None


def require_route_projection(row, current, event_id):
    if row is None or row["attempt_id"] is None:
        raise PendingInputConflict("Personal route projection is unavailable.")
    normalized = dict(row)
    normalized["payload_json"] = json.loads(normalized["payload_json"])
    expected = dict(
        attempt_id=current.attempt_id,
        conversation_id=current.session_id,
        request_key_digest=current.request_key_digest,
        state=current.state,
        revision=current.revision,
        turn_id=current.turn_id,
        latest_event_id=event_id,
        payload_json=current.payload(),
    )
    if normalized != expected:
        raise PendingInputConflict("Personal route contradicts canonical facts.")
