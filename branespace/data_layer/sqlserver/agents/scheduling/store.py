"""SQLServer schedule projections validated against canonical occurrence facts."""

from contextlib import closing, contextmanager

from branespace.data_layer.common.agent_custody.scheduling import record_reads, record_writes
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlserver.agents.inputs.commands import PersonalCommandContentStore
from branespace.data_layer.sqlserver.agents.routing.attempts import SQLServerRoutingAttemptStore
from branespace.data_layer.sqlserver.database.event_queries import identity_match
from branespace.data_layer.sqlserver.database.records import insert, project
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.sqlserver.database.statements import (
    iter_rows,
)
from branespace.data_layer.sqlserver.database.statements import (
    row as native_row,
)
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.kernel.domain.agents.scheduling.contract import utc_time
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    SOURCE,
    Occurrence,
    Schedule,
    ScheduleConflict,
    identity,
    require_schedule_transition,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.identity_facts import require_brane_fact

from .definitions import ScheduleDefinitions
from .references import ScheduledReferences


class SQLServerScheduleStore:
    def __init__(
        self, connection, transactions, *, content=None, models=None, require_readable=None
    ):
        self._connection = self.db = connection
        self._transactions = transactions
        self._content = content
        commands = (
            None
            if models is None
            else PersonalCommandContentStore(
                connection,
                transactions,
                content=content,
                models=models,
                require_readable=require_readable,
            )
        )
        self._definitions = ScheduleDefinitions(connection, content, commands, transactions)
        self.events = SQLServerEventStore(connection, transactions)
        self._references = ScheduledReferences(connection, self.events)
        self._branes = SQLServerBraneStore(connection, transactions)
        self._relations = SQLServerRelationStore(connection, transactions)
        self._routing = SQLServerRoutingAttemptStore(connection, transactions)

    @contextmanager
    def _atomic(self):
        with self._transactions.savepoint():
            yield

    def _snapshot(self):
        return authority_snapshot(self.db, self._transactions)

    def _writer(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    _event = record_reads._event

    def read_claim_facts(self, request, *, scope):
        from branespace.data_layer.common.agent_custody.scheduling.claim_reads import read_claim

        return read_claim(self, request, scope=scope, engine="sqlserver")

    def apply_claim(self, facts, plan, *, scope):
        from branespace.data_layer.common.agent_custody.scheduling.claim_writes import apply_claim

        return apply_claim(self, facts, plan, scope=scope, engine="sqlserver")

    def read_collection(self, request):
        from branespace.data_layer.common.agent_custody.scheduling.collection import read_collection

        with self._snapshot():
            return read_collection(self, request, "sqlserver")

    def definition(self, definition_id):
        identity(definition_id)
        with self._snapshot():
            row = native_row(
                self._connection,
                "SELECT * FROM scheduled_task_definitions WHERE definition_id = %(1)s",
                (definition_id,),
            )
            event = self._event(definition_id, "definition")
            if row is None:
                raise ScheduleConflict("Schedule definition is unavailable.")
            value = dict(schedule_id=row["schedule_id"], content_object_id=row["content_object_id"])
            identity(value["schedule_id"])
            ObjectId(value["content_object_id"])
            if event.payload != value:
                raise ScheduleConflict("Schedule definition does not match canonical state.")
            return value

    definition_content = record_reads.definition_content

    def definition_is_current(self, definition_id):
        with self._snapshot():
            self.definition(definition_id)
            fact = self.events.get_event(definition_id)
            cutoff = native_row(
                self._connection,
                "SELECT MAX(sequence) AS cutoff FROM events "
                "WHERE event_type='kernel.storage.history_transitioned.v1'",
            )["cutoff"]
            return cutoff is None or fact.sequence > cutoff

    def _require_occurrence_history(self, definition_id, latest_event_id):
        first = self.events.get_event(definition_id)
        last = self._event(latest_event_id, "occurrence")
        crossed = native_row(
            self._connection,
            "SELECT MAX(sequence) AS cutoff FROM events WHERE "
            "event_type='kernel.storage.history_transitioned.v1' AND sequence>%(1)s AND sequence<=%(2)s",
            (first.sequence, last.sequence),
        )["cutoff"]
        if first.sequence >= last.sequence or crossed is not None:
            raise ScheduleConflict("Scheduled occurrence crosses its captured history.")

    save = record_writes.save
    _save = record_writes._save

    def _define(self, schedule_id, content_object_id, *, scope):
        self._writer(scope)
        identity(schedule_id)
        ObjectId(content_object_id)
        value = dict(schedule_id=schedule_id, content_object_id=content_object_id)
        with repository_write(self, scope):
            event = self.events.append(
                event_type=SOURCE + ".definition",
                actor_id="local.node.operator",
                source=SOURCE,
                payload=value,
            )
            native_execute(
                self._connection,
                "INSERT INTO scheduled_task_definitions VALUES (%(1)s, %(2)s, %(3)s)",
                (event.id, schedule_id, content_object_id),
            )
            return event.id

    def _get(self, value_id, cls, table, key, kind):
        identity(value_id)
        with self._snapshot():
            row = native_row(
                self._connection,
                f"SELECT * FROM {table} WHERE {key}=%(identity)s",
                {"identity": value_id},
            )
            latest = native_row(
                self._connection,
                "SELECT latest_event_id AS id FROM scheduled_current_events "
                "WHERE kind=%(kind)s AND record_key=%(identity)s AND record_id=%(identity)s",
                {"kind": kind, "identity": value_id},
            )
            brane = self._branes.get_brane(value_id)
            if row is None and latest is None and (brane is None):
                return None
            if (
                row is None
                or latest is None
                or brane is None
                or (latest["id"] != row["latest_event_id"])
            ):
                raise ScheduleConflict("Schedule projection does not match canonical state.")
            value = cls(**{field: row[field] for field in cls.__dataclass_fields__})
            if self._event(row["latest_event_id"], kind).payload != value.payload():
                raise ScheduleConflict("Schedule projection does not match canonical state.")
            require_brane_fact(
                brane,
                self.events.get_event(brane.source_event_id),
                brane_type="core.scheduled." + kind + ".v1",
            )
            definition = self.definition(value.definition_id)
            deleted = self._references.require(value)
            if cls is Schedule:
                if definition["schedule_id"] != value.schedule_id:
                    raise ScheduleConflict("Schedule definition belongs to another task.")
                self._require_relation(
                    value,
                    "definition:" + value.definition_id,
                    "content",
                    definition["content_object_id"],
                    object_target=True,
                )
            else:
                self._require_occurrence_history(value.definition_id, row["latest_event_id"])
                self._require_relation(value, "schedule", "schedule", definition["schedule_id"])
                for role in ("session_id", "turn_id"):
                    target = getattr(value, role)
                    if target is not None and not deleted:
                        self._require_relation(value, role, role.removesuffix("_id"), target)
            return value

    get = record_reads.get
    occurrence = record_reads.occurrence

    def _inventory(self, *, kind, key, table, order_key, predicate, args, limit, descending=False):
        direction = "DESC" if descending else "ASC"
        fields = (
            (key, order_key, "state", "definition_id", "turn_id")
            if kind == "occurrence"
            else (key, order_key, "state")
        )

        columns = ", ".join(
            f"record_id AS {field}"
            if field == key
            else f"ordering AS {field}"
            if field == order_key
            else field
            for field in fields
        )
        query = f"""WITH canonical AS (
            SELECT {columns} FROM scheduled_current_events WHERE kind=%(kind)s
        ), candidates AS (
            SELECT {", ".join(fields)} FROM canonical WHERE ({predicate}) OR {key} IS NULL
            UNION SELECT {", ".join(fields)} FROM {table} WHERE ({predicate}) OR {key} IS NULL
        ) SELECT {key} AS [identity], MIN({order_key}) AS ordering FROM candidates
        GROUP BY {key} ORDER BY ordering {direction},
        {key} COLLATE Latin1_General_100_BIN2_UTF8 OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"""
        params = {"kind": kind, "limit": limit} | args
        if limit is None:
            query = query.removesuffix(" OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY")
            params.pop("limit")
        yield from iter_rows(self._connection, query, params)

    def list(self, *, due_at=None):
        if due_at is not None:
            utc_time(due_at)
        with self._snapshot():
            rows = tuple(
                self._inventory(
                    kind="schedule",
                    key="schedule_id",
                    table="scheduled_tasks",
                    order_key="next_at",
                    predicate=(
                        "state != 'deleted'"
                        if due_at is None
                        else "state='active' AND next_at<=%(due_at)s"
                    ),
                    args={} if due_at is None else {"due_at": due_at},
                    limit=MAX_SCHEDULES + 1,
                )
            )
            if len(rows) > MAX_SCHEDULES:
                raise ScheduleConflict("Schedule inventory exceeds its bound.")
            values = tuple(self.get(row["identity"]) for row in rows)
            if any(value is None or value.state == "deleted" for value in values):
                raise ScheduleConflict("Schedule inventory is inconsistent.")
            return values

    def occurrences(self, schedule_id=None, *, active=False, limit=100, turn_id=None):
        if type(active) is not bool or type(limit) is not int or (not 1 <= limit <= 100):
            raise ScheduleConflict("Invalid occurrence inventory bound.")
        where, args = ([], {})
        if schedule_id is not None:
            identity(schedule_id)
            where.append(
                f"definition_id IN (SELECT definition_id FROM scheduled_task_definitions "
                f"WHERE schedule_id=%(schedule_id)s UNION SELECT id FROM events WHERE "
                f"event_type='kernel.scheduling.definition' AND "
                f"{identity_match('schedule_id')}"
                f")"
            )
            args["schedule_id"] = schedule_id
        if active:
            where.append("state IN ('claimed','running')")
        if turn_id is not None:
            identity(turn_id)
            where.append("turn_id=%(turn_id)s")
            args["turn_id"] = turn_id
        with (
            self._snapshot(),
            closing(
                self._inventory(
                    kind="occurrence",
                    key="occurrence_id",
                    table="scheduled_occurrences",
                    order_key="due_at",
                    predicate=" AND ".join(where) or "1 = 1",
                    args=args,
                    limit=None if active else limit,
                    descending=True,
                )
            ) as rows,
        ):
            values = []
            for row in rows:
                value = self.occurrence(row["identity"])
                if (
                    value is None
                    or (active and value.state not in {"claimed", "running"})
                    or (turn_id is not None and value.turn_id != turn_id)
                    or (
                        schedule_id is not None
                        and self.definition(value.definition_id)["schedule_id"] != schedule_id
                    )
                ):
                    raise ScheduleConflict("Occurrence inventory is inconsistent.")
                if active and not self.definition_is_current(value.definition_id):
                    continue
                values.append(value)
                if active and len(values) > limit:
                    raise ScheduleConflict("Active occurrence inventory exceeds its bound.")
            return tuple(values)

    _current_intake = record_reads._current_intake

    put = record_writes.put
    _create_brane = record_writes._create_brane
    _write = record_writes._write
    _require_relation = record_reads._require_relation

    _relate = record_writes._relate

    def _project(self, value, event_id):
        self._references.ensure(value)
        table = "scheduled_tasks" if type(value) is Schedule else "scheduled_occurrences"
        fields = value.__dataclass_fields__
        project(
            self._connection,
            self._transactions,
            table,
            {field: getattr(value, field) for field in fields} | {"latest_event_id": event_id},
            keys=(next(iter(fields)),),
        )

    link_submission = record_writes.link_submission
    conversation_deleted = record_reads.conversation_deleted
    retire_conversation = record_writes.retire_conversation

    def rebuild(self, *, scope=None):
        self._writer(scope)
        with self._transactions.savepoint():
            with repository_write(self, scope):
                for table in (
                    "scheduled_occurrences",
                    "scheduled_tasks",
                    "scheduled_task_definitions",
                    "scheduled_definition_metadata",
                    "scheduled_turn_refs",
                    "scheduled_conversation_refs",
                ):
                    native_execute(self._connection, "DELETE FROM " + table)
            with closing(
                iter_rows(
                    self._connection,
                    (
                        "SELECT id,event_type FROM events WHERE event_type IN "
                        "(%(definition)s,%(schedule)s,%(occurrence)s) ORDER BY sequence"
                    ),
                    {
                        kind: SOURCE + "." + kind
                        for kind in ("definition", "schedule", "occurrence")
                    },
                )
            ) as facts:
                for record in facts:
                    kind = record["event_type"].removeprefix(SOURCE + ".")
                    event = self._event(record["id"], kind)
                    value = dict(event.payload)
                    if kind == "definition":
                        identity(value["schedule_id"])
                        ObjectId(value["content_object_id"])
                        self._definitions.rebuild(value, scope=scope)
                        with repository_write(self, scope):
                            insert(
                                self._connection,
                                "scheduled_task_definitions",
                                {"definition_id": event.id} | value,
                            )
                    else:
                        cls = Schedule if kind == "schedule" else Occurrence
                        current = cls(**value)
                        table = "scheduled_tasks" if kind == "schedule" else "scheduled_occurrences"
                        key = "schedule_id" if kind == "schedule" else "occurrence_id"
                        previous = native_row(
                            self._connection,
                            f"SELECT * FROM {table} WHERE {key}=%(identity)s",
                            {"identity": getattr(current, key)},
                        )
                        previous = (
                            None
                            if previous is None
                            else cls(
                                **{field: previous[field] for field in cls.__dataclass_fields__}
                            )
                        )
                        require_schedule_transition(current, previous)
                        with repository_write(self, scope):
                            self._project(current, event.id)
            for table, key, read in (
                ("scheduled_tasks", "schedule_id", self.get),
                ("scheduled_occurrences", "occurrence_id", self.occurrence),
            ):
                with closing(
                    iter_rows(self._connection, "SELECT " + key + " FROM " + table)
                ) as records:
                    for record in records:
                        read(record[key])
