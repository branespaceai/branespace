"""Native schedule definitions and captured execution fields in one selected database."""

import json

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlserver.database.statements import execute, row
from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    ScheduleConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId


class ScheduleDefinitions:
    def __init__(self, connection, content, commands, transactions):
        self._connection, self._content, self._commands = connection, content, commands
        self._transactions = transactions

    @staticmethod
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

    def rebuild(self, definition, *, scope):
        identity = definition["content_object_id"]
        if self._commands is None:
            raise ScheduleConflict("Schedule command custody is unavailable.")
        if self._fields(identity) is None:
            with repository_write(self, scope):
                self._commands.discard_fields(identity, scope=scope)
        self.capture(identity, *self.parse(self._raw(definition)), scope=scope)

    def _fields(self, object_id):
        return row(
            self._connection,
            "SELECT title,provider_id,conversation_mode,frequency,timezone,hour,minute,weekday,"
            "monthday,once_at, CASE WHEN command_kind='ordinary_text' THEN 'ordinary' ELSE "
            "command_kind END AS family "
            "FROM scheduled_definition_metadata m JOIN personal_command_kinds c ON "
            "c.object_id=m.object_id WHERE m.object_id=%(1)s",
            (object_id,),
        )

    def _insert(self, values):
        execute(
            self._connection,
            "INSERT INTO scheduled_definition_metadata(object_id,title,provider_id,conversation_mode,"
            "frequency,timezone,hour,minute,weekday,monthday,once_at) "
            "VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s,%(9)s,%(10)s,%(11)s)",
            values,
        )
