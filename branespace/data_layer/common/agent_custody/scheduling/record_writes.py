"""Common schedule writes on the selected store's own transaction and projections."""

import hashlib
from uuid import UUID, uuid5

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.agents.scheduling.contract import utc_time
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    SOURCE,
    Occurrence,
    Schedule,
    ScheduleConflict,
    ScheduledConversationBusy,
    identity,
    require_schedule_transition,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.objects import structured_content_identity

REBUILD_CLEAR_ORDER = (
    "scheduled_occurrences",
    "scheduled_tasks",
    "scheduled_task_definitions",
    "scheduled_definition_metadata",
    "scheduled_turn_refs",
    "scheduled_conversation_refs",
)


def capture(self, object_id, metadata, command, *, scope):
    if self._commands is None:
        raise ScheduleConflict("Schedule command custody is unavailable.")
    self._commands.capture_fields(object_id, command, scope=scope)
    existing = self._fields(object_id)
    if existing is not None:
        if self._metadata(existing) != metadata:
            raise ScheduleConflict("Schedule metadata conflicts with captured intent.")
        return
    values = (
        object_id,
        metadata.title,
        metadata.provider_id,
        metadata.conversation_mode,
        metadata.frequency,
        metadata.timezone,
        metadata.hour,
        metadata.minute,
        metadata.weekday,
        metadata.monthday,
        metadata.once_at or None,
    )
    with repository_write(self, scope):
        self._insert(values)


def save(self, schedule_id, content, *, state, next_at, previous=None, scope=None):
    self._writer(scope)
    with self._atomic():
        return self._save(
            schedule_id, content, state=state, next_at=next_at, previous=previous, scope=scope
        )


def _save(self, schedule_id, content, *, state, next_at, previous=None, scope=None):
    """Create the parent, retained body, definition and current state in one writer."""
    self._writer(scope)
    identity(schedule_id)
    if self._content is None:
        raise ScheduleConflict("Schedule content custody is unavailable.")
    if self.get(schedule_id) != previous:
        raise ScheduleConflict("This task changed. Refresh before editing.")
    if state not in {"active", "paused"} or (state == "active" and next_at is None):
        raise ScheduleConflict("Invalid saved schedule state.")
    if next_at is not None:
        utc_time(next_at)
    if previous is not None and previous.state == "deleted":
        raise ScheduleConflict("This schedule was deleted.")
    structured_content_identity(content)
    if len(content) > 65_536:
        raise ScheduleConflict("Scheduled instructions are too large.")
    metadata, command = self._definitions.parse(content)
    with repository_write(self, scope):
        if previous is None:
            self._create_brane(schedule_id, "schedule")
    stored = self._content.publish(
        brane_id=schedule_id,
        schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
        content=content,
        scope=scope,
    )
    self._definitions.capture(stored.object_id.value, metadata, command, scope=scope)
    definition_id = self._define(schedule_id, stored.object_id.value, scope=scope)
    value = Schedule(
        schedule_id,
        1 if previous is None else previous.revision + 1,
        definition_id,
        state,
        next_at,
        None
        if previous is None
        or (
            previous.conversation_id is not None
            and self.conversation_deleted(previous.conversation_id)
        )
        else previous.conversation_id,
    )
    require_schedule_transition(value, previous)
    with repository_write(self, scope):
        return self._write(value, previous, self.definition(definition_id))


def put(self, value, *, previous=None, scope=None):
    self._writer(scope)
    if type(value) not in (Schedule, Occurrence):
        raise ScheduleConflict("Invalid schedule record.")
    is_schedule = type(value) is Schedule
    kind = "schedule" if is_schedule else "occurrence"
    key = "schedule_id" if is_schedule else "occurrence_id"
    value_id = getattr(value, key)
    current = self.get(value_id) if is_schedule else self.occurrence(value_id)
    if current != previous:
        raise ScheduleConflict("This task changed. Refresh before editing.")
    require_schedule_transition(value, previous)
    definition = self.definition(value.definition_id)
    if not self.definition_is_current(value.definition_id) and (
        not is_schedule or value.state not in {"paused", "deleted"}
    ):
        raise ScheduleConflict("Review and resume this restored task before starting new work.")
    if is_schedule and definition["schedule_id"] != value_id:
        raise ScheduleConflict("Schedule definition belongs to another task.")
    with repository_write(self, scope):
        if previous is None:
            if is_schedule:
                raise ScheduleConflict("A new schedule requires its retained definition.")
            self._create_brane(value_id, kind)
    with repository_write(self, scope):
        return self._write(value, previous, definition)


def _create_brane(self, value_id, kind):
    brane_type = "core.scheduled." + kind + ".v1"
    creation = self.events.append(
        event_type=BRANE_CREATED_EVENT_TYPE,
        source=BRANE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload={"brane_id": value_id, "brane_type": brane_type},
    )
    self._branes.create_brane(brane_id=value_id, brane_type=brane_type, source_event_id=creation.id)


def _write(self, value, previous, definition):
    is_schedule = type(value) is Schedule
    kind = "schedule" if is_schedule else "occurrence"
    value_id = value.schedule_id if is_schedule else value.occurrence_id
    event = self.events.append(
        event_type=SOURCE + "." + kind,
        actor_id="local.node.operator",
        source=SOURCE,
        payload=value.payload(),
    )
    if is_schedule and (previous is None or value.definition_id != previous.definition_id):
        self._relate(
            value_id,
            "definition:" + value.definition_id,
            "content",
            definition["content_object_id"],
            event.id,
            object_target=True,
        )
    if not is_schedule:
        if previous is None:
            self._relate(value_id, "schedule", "schedule", definition["schedule_id"], event.id)
        for role in ("session_id", "turn_id"):
            target = getattr(value, role)
            if target is not None and (previous is None or getattr(previous, role) != target):
                self._relate(value_id, role, role.removesuffix("_id"), target, event.id)
    self._project(value, event.id)
    return value


def _relate(self, value_id, name, role, target, event_id, *, object_target=False):
    self._relations.create_relation(
        relation_id=str(uuid5(UUID(value_id), name)),
        relation_type="core.scheduled." + role,
        source_event_id=event_id,
        participants=(
            RelationParticipant("source", RelationTargetType.BRANE, value_id, 1),
            RelationParticipant(
                role,
                RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                target,
                2,
            ),
        ),
    )


def link_submission(self, session_id, key, turn_id, *, scope=None):
    self._writer(scope)
    if key.startswith("routed-turn-"):
        routing = self._routing.get(key.removeprefix("routed-turn-"))
        if routing is None:
            return
        matches = [
            item
            for item in self.occurrences(active=True)
            if "sha256:"
            + hashlib.sha256(canonical_json_bytes("scheduled-" + item.occurrence_id)).hexdigest()
            == routing.request_key_digest
        ]
        if not matches:
            return
        if len(matches) != 1:
            raise ScheduleConflict("Scheduled routing custody is ambiguous.")
        (value,) = matches
    elif key.startswith("scheduled-"):
        value = self.occurrence(key.removeprefix("scheduled-"))
    else:
        return
    if value is None or value.state != "claimed" or value.session_id != session_id:
        raise ScheduleConflict("Scheduled admission is no longer current.")
    self.put(value.advance(state="running", turn_id=turn_id), previous=value, scope=scope)


def retire_conversation(self, session_id, deletion_event_id, *, scope):
    self._writer(scope)
    if any(value.session_id == session_id for value in self.occurrences(active=True)):
        raise ScheduledConversationBusy("A scheduled occurrence still owns this conversation.")
    with repository_write(self, scope):
        self._references.retire(session_id, deletion_event_id)
