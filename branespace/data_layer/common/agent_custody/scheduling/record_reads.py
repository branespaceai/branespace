"""Single-record schedule validation and intake filtering for all storage adapters."""

import json
from uuid import UUID, uuid5

from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    SOURCE,
    Occurrence,
    Schedule,
    ScheduleConflict,
    identity,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.identity_facts import require_brane_fact


def parse(raw):
    value = json.loads(raw)
    metadata = ScheduleMetadata.from_definition(value)
    if canonical_json_bytes(value) != raw:
        raise ScheduleConflict("Scheduled instructions must use their canonical encoding.")
    if len(raw) > 65_536:
        raise ScheduleConflict("Scheduled instructions are too large.")
    return metadata, canonical_json_bytes(
        dict(family=value["family"], submission=value["submission"])
    )


def _metadata(self, fields):
    fields["once_at"] = fields["once_at"] or ""
    return ScheduleMetadata(**fields)


def _raw(self, definition):
    raw = self._content.read(
        brane_id=definition["schedule_id"],
        schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
        object_id=ObjectId(definition["content_object_id"]),
        max_bytes=65_536,
    )
    if raw is None:
        raise ScheduleConflict("Scheduled instructions are unavailable.")
    return raw


def read(self, definition):
    if self._content is None or self._commands is None:
        raise ScheduleConflict("Schedule command custody is unavailable.")
    identity = ObjectId(definition["content_object_id"])
    stored = self._content.inspect_reference(
        brane_id=definition["schedule_id"],
        schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
        object_id=identity,
    )
    if stored.size_bytes > 65_536:
        raise ScheduleConflict("Scheduled instructions exceed their read bound.")
    fields = self._fields(identity.value)
    if fields is None:
        raise ScheduleConflict("Schedule metadata projection is unavailable.")
    metadata = self._metadata(fields)
    command = self._commands.read_fields(identity.value)
    value = metadata.payload(command["submission"])
    raw = canonical_json_bytes(value)
    if (
        command["family"] != metadata.family
        or "surface" in command
        or len(raw) != stored.size_bytes
        or ObjectId.from_bytes(raw) != identity
    ):
        raise ScheduleConflict("Schedule fields differ from captured intent.")
    return value


def _event(self, event_id, kind):
    event = self.events.get_event(event_id)
    if (
        event is None
        or event.source != SOURCE
        or event.event_type != SOURCE + "." + kind
        or event.actor_id != "local.node.operator"
    ):
        raise ScheduleConflict("Schedule canonical authority is invalid.")
    return event


def _current_intake(self, events, rows):
    identities = dict.fromkeys(
        [e.payload.get("occurrence_id") for e in events if e.event_type == SOURCE + ".occurrence"]
        + [row["occurrence_id"] for row in rows]
    )
    historical = set()
    for occurrence_id in identities:
        value = self.occurrence(occurrence_id)
        if value is None:
            raise ScheduleConflict("Scheduled intake projection is unavailable.")
        if not self.definition_is_current(value.definition_id):
            historical.add(occurrence_id)
    return (
        [
            e
            for e in events
            if not (
                e.event_type == SOURCE + ".occurrence"
                and e.payload.get("occurrence_id") in historical
            )
        ],
        [row for row in rows if row["occurrence_id"] not in historical],
    )


def _require_relation(self, value, name, role, target, *, object_target=False):
    is_schedule = type(value) is Schedule
    key = "schedule_id" if is_schedule else "occurrence_id"
    value_id = getattr(value, key)
    relation = self._relations.get_relation(str(uuid5(UUID(value_id), name)))
    participants = (
        RelationParticipant("source", RelationTargetType.BRANE, value_id, 1),
        RelationParticipant(
            role,
            RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
            target,
            2,
        ),
    )
    if (
        relation is None
        or relation.relation_type != "core.scheduled." + role
        or relation.participants != participants
        or relation.schema_version != 1
        or relation.weight != 1.0
    ):
        raise ScheduleConflict("Schedule relation does not match canonical state.")
    event = self._event(relation.source_event_id, "schedule" if is_schedule else "occurrence")
    if (
        event.payload.get(key) != value_id
        or event.payload.get("definition_id") != value.definition_id
        or (name in {"session_id", "turn_id"} and event.payload.get(name) != target)
    ):
        raise ScheduleConflict("Schedule relation provenance is invalid.")


def validated_definition(row, event):
    if row is None:
        raise ScheduleConflict("Schedule definition is unavailable.")
    value = dict(schedule_id=row["schedule_id"], content_object_id=row["content_object_id"])
    identity(value["schedule_id"])
    ObjectId(value["content_object_id"])
    if event.payload != value:
        raise ScheduleConflict("Schedule definition does not match canonical state.")
    return value


def projected_record(cls, row):
    return cls(**{field: row[field] for field in cls.__dataclass_fields__})


def validated_record(store, cls, kind, row, latest, brane):
    if row is None and latest is None and brane is None:
        return None
    if row is None or latest is None or brane is None or latest["id"] != row["latest_event_id"]:
        raise ScheduleConflict("Schedule projection does not match canonical state.")
    value = projected_record(cls, row)
    if store._event(row["latest_event_id"], kind).payload != value.payload():
        raise ScheduleConflict("Schedule projection does not match canonical state.")
    require_brane_fact(
        brane,
        store.events.get_event(brane.source_event_id),
        brane_type="core.scheduled." + kind + ".v1",
    )
    definition = store.definition(value.definition_id)
    deleted = store._references.require(value)
    if cls is Schedule:
        if definition["schedule_id"] != value.schedule_id:
            raise ScheduleConflict("Schedule definition belongs to another task.")
        store._require_relation(
            value,
            "definition:" + value.definition_id,
            "content",
            definition["content_object_id"],
            object_target=True,
        )
    else:
        store._require_occurrence_history(value.definition_id, row["latest_event_id"])
        store._require_relation(value, "schedule", "schedule", definition["schedule_id"])
        for role in ("session_id", "turn_id"):
            target = getattr(value, role)
            if target is not None and not deleted:
                store._require_relation(value, role, role.removesuffix("_id"), target)
    return value


def definition_content(self, definition_id):
    with self._snapshot():
        return self._definitions.read(self.definition(definition_id))


def get(self, schedule_id):
    return self._get(schedule_id, Schedule, "scheduled_tasks", "schedule_id", "schedule")


def occurrence(self, occurrence_id):
    return self._get(
        occurrence_id, Occurrence, "scheduled_occurrences", "occurrence_id", "occurrence"
    )


def schedule_inventory(store, rows, *, limit):
    if len(rows) > limit:
        raise ScheduleConflict("Schedule inventory exceeds its bound.")
    values = tuple(store.get(row["identity"]) for row in rows)
    if any(value is None or value.state == "deleted" for value in values):
        raise ScheduleConflict("Schedule inventory is inconsistent.")
    return values


def occurrence_inventory(store, rows, *, schedule_id, active, limit, turn_id):
    values = []
    for row in rows:
        value = store.occurrence(row["identity"])
        if (
            value is None
            or (active and value.state not in {"claimed", "running"})
            or (turn_id is not None and value.turn_id != turn_id)
            or (
                schedule_id is not None
                and store.definition(value.definition_id)["schedule_id"] != schedule_id
            )
        ):
            raise ScheduleConflict("Occurrence inventory is inconsistent.")
        if active and not store.definition_is_current(value.definition_id):
            continue
        values.append(value)
        if active and len(values) > limit:
            raise ScheduleConflict("Active occurrence inventory exceeds its bound.")
    return tuple(values)


def conversation_deleted(self, session_id):
    with self._snapshot():
        return self._references.conversation(session_id)["deletion_event_id"] is not None
