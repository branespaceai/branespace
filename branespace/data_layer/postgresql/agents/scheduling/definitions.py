"""Native schedule metadata projection; captured command normalization is separate."""

import json

from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    ScheduleConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId


class ScheduleDefinitions:
    def __init__(self, connection, content):
        self._connection, self._content = connection, content

    @staticmethod
    def parse(raw):
        value = json.loads(raw)
        metadata = ScheduleMetadata.from_definition(value)
        if canonical_json_bytes(value) != raw:
            raise ScheduleConflict("Scheduled instructions must use their canonical encoding.")
        if len(raw) > 65_536:
            raise ScheduleConflict("Scheduled instructions are too large.")
        return metadata

    def capture(self, object_id, metadata):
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
            metadata.family,
            metadata.frequency,
            metadata.timezone,
            metadata.hour,
            metadata.minute,
            metadata.weekday,
            metadata.monthday,
            metadata.once_at or None,
        )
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
        fields = self._fields(definition["content_object_id"])
        if fields is None:
            raise ScheduleConflict("Schedule metadata projection is unavailable.")
        metadata = self._metadata(fields)
        raw = self._raw(definition)
        # Only the not-yet-normalized execution command is read from its encoding.
        # Metadata never falls back to JSON, even when that copy is intact.
        value = metadata.payload(json.loads(raw)["submission"])
        if canonical_json_bytes(value) != raw:
            raise ScheduleConflict("Schedule metadata differs from captured intent.")
        return value

    def rebuild(self, definition):
        self.capture(definition["content_object_id"], self.parse(self._raw(definition)))

    def _fields(self, object_id):
        row = self._connection.execute(
            "SELECT title,provider_id,conversation_mode,family,frequency,timezone,hour,minute,weekday,monthday,once_at "
            "FROM scheduled_definition_metadata WHERE object_id=%s",
            (object_id,),
        ).fetchone()
        return None if row is None else dict(row)

    def _insert(self, values):
        self._connection.execute(
            "INSERT INTO scheduled_definition_metadata(object_id,title,provider_id,conversation_mode,"
            "family,frequency,timezone,hour,minute,weekday,monthday,once_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            values,
        )
