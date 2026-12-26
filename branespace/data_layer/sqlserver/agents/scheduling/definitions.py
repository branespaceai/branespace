"""Native schedule definitions and captured execution fields in one selected database."""

from branespace.data_layer.common.agent_custody.scheduling import record_reads, record_writes
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlserver.database.statements import execute, row
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict


class ScheduleDefinitions:
    def __init__(self, connection, content, commands, transactions):
        self._connection, self._content, self._commands = connection, content, commands
        self._transactions = transactions

    parse = staticmethod(record_reads.parse)

    capture = record_writes.capture
    _metadata = record_reads._metadata
    _raw = record_reads._raw
    read = record_reads.read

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
