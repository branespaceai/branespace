"""Private local schedule access through the startup-supplied session."""

import json
from contextlib import contextmanager

from branespace.app.services.agents.sessions.personal.projections import require_session
from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership


class PrivateSchedules:
    def __init__(self, context):
        self.context = context
        self.store = context.session.schedules

    def _owned(self, value):
        if value is not None:
            resource = value.schedule_id if type(value) is Schedule else value.occurrence_id
            if (
                self.context.session.ownership.get_owned(resource, self.context.principal_scope)
                is None
            ):
                raise ScheduleConflict("Scheduled task authority is unavailable.")
        return value

    def definition(self, definition_id):
        value = self.store.definition(definition_id)
        if self.get(value["schedule_id"]) is None:
            raise ScheduleConflict("Scheduled task authority is unavailable.")
        return value

    def define(self, schedule_id, content_object_id):
        self.get(schedule_id)
        return self.store.define(schedule_id, content_object_id, scope=self.context.scope)

    def definition_content(self, definition_id):
        value = self.definition(definition_id)
        raw = self.context.session.structured_content.read(
            brane_id=value["schedule_id"],
            schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
            object_id=ObjectId(value["content_object_id"]),
            max_bytes=65_536,
        )
        if raw is None:
            raise ScheduleConflict("Scheduled instructions are unavailable.")
        return json.loads(raw)

    def publish_definition(self, definition_id, raw):
        value = self.definition(definition_id)
        stored = self.context.session.structured_content.publish(
            brane_id=value["schedule_id"],
            schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
            content=raw,
            scope=self.context.scope,
        )
        if stored.object_id.value != value["content_object_id"]:
            raise ScheduleConflict("Scheduled instructions differ from their definition.")

    def get(self, schedule_id):
        return self._owned(self.store.get(schedule_id))

    def occurrence(self, occurrence_id):
        return self._owned(self.store.occurrence(occurrence_id))

    def list(self):
        return tuple(self._owned(value) for value in self.store.list())

    def occurrences(self, schedule_id=None, *, active=False, limit=100, turn_id=None):
        return tuple(
            self._owned(value)
            for value in self.store.occurrences(
                schedule_id, active=active, limit=limit, turn_id=turn_id
            )
        )

    def put(self, value, *, previous=None):
        if previous is not None:
            self._owned(previous)
        if type(value) is not Schedule:
            self.definition(value.definition_id)
            if value.session_id is not None:
                require_session(self.context, value.session_id)
        result = self.store.put(value, previous=previous, scope=self.context.scope)
        if previous is None:
            record_resource_ownership(
                registry=self.context.registry,
                ownership=self.context.session.ownership,
                transaction_scope=self.context.scope,
                principal_scope=self.context.principal_scope,
                resource_id=value.schedule_id if type(value) is Schedule else value.occurrence_id,
                actor_id="local.node.operator",
            )
        return result

    def turn(self, turn_id):
        value = self.context.session.turns.get(turn_id)
        if value is not None:
            require_session(self.context, value.conversation_id)
        return value

    def rebuild(self):
        self.store.rebuild(scope=self.context.scope)


@contextmanager
def schedule_session(execution, *, readonly=False):
    with personal_turn_session(
        execution, readonly=readonly, profiles=execution.view_profiles
    ) as context:
        if readonly:
            context.session.require_coherent_read()
        else:
            context.session.require_participants(context.scope)
        yield PrivateSchedules(context)
