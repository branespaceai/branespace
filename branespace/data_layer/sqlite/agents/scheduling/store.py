"""SQLite schedule projections validated against canonical occurrence facts."""

from contextlib import closing, contextmanager, nullcontext

from branespace.data_layer.common.agent_custody.scheduling import record_reads, record_writes
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.agents.pending_inputs.commands import PersonalCommandContentStore
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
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


class SQLiteScheduleStore:
    def __init__(
        self, connection, transactions=None, *, content=None, models=None, require_readable=None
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
        self.events = SQLiteEventStore(connection)
        self._references = ScheduledReferences(connection, self.events)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)
        self._routing = SQLiteRoutingAttemptStore(connection, transactions)

    @contextmanager
    def _atomic(self):
        self._connection.execute("SAVEPOINT scheduled_definition")
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK TO scheduled_definition")
            self._connection.execute("RELEASE scheduled_definition")
            raise
        else:
            self._connection.execute("RELEASE scheduled_definition")

    def _snapshot(self):
        return (
            nullcontext()
            if self.db.in_transaction
            else sqlite_read_snapshot(self.db, transactions=self._transactions)
        )

    def _writer(self, scope):
        if self._transactions is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        elif scope is not None or not self.db.in_transaction:
            raise ScheduleConflict("A schedule writer transaction is required.")

    _event = record_reads._event

    def read_claim_facts(self, request, *, scope):
        from branespace.data_layer.common.agent_custody.scheduling.claim_reads import read_claim

        return read_claim(self, request, scope=scope, engine="sqlite")

    def apply_claim(self, facts, plan, *, scope):
        from branespace.data_layer.common.agent_custody.scheduling.claim_writes import apply_claim

        return apply_claim(self, facts, plan, scope=scope, engine="sqlite")

    def read_collection(self, request):
        from branespace.data_layer.common.agent_custody.scheduling.collection import read_collection

        with self._snapshot():
            return read_collection(self, request, "sqlite")

    def definition(self, definition_id):
        identity(definition_id)
        with self._snapshot():
            row = self.db.execute(
                "SELECT * FROM scheduled_task_definitions WHERE definition_id = ?", (definition_id,)
            ).fetchone()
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
            cutoff = self.db.execute(
                "SELECT MAX(sequence) AS cutoff FROM events "
                "WHERE event_type='kernel.storage.history_transitioned.v1'"
            ).fetchone()[0]
            return cutoff is None or fact.sequence > cutoff

    def _require_occurrence_history(self, definition_id, latest_event_id):
        first = self.events.get_event(definition_id)
        last = self._event(latest_event_id, "occurrence")
        crossed = self.db.execute(
            "SELECT MAX(sequence) AS cutoff FROM events WHERE "
            "event_type='kernel.storage.history_transitioned.v1' AND sequence>? AND sequence<=?",
            (first.sequence, last.sequence),
        ).fetchone()[0]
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
            self.db.execute(
                "INSERT INTO scheduled_task_definitions VALUES (?, ?, ?)",
                (event.id, schedule_id, content_object_id),
            )
            return event.id

    def _get(self, value_id, cls, table, key, kind):
        identity(value_id)
        with self._snapshot():
            row = self.db.execute(f"SELECT * FROM {table} WHERE {key} = ?", (value_id,)).fetchone()
            latest = self.db.execute(
                """SELECT latest_event_id AS id FROM scheduled_current_events
                WHERE kind=? AND record_key=json_quote(?)""",
                (kind, value_id),
            ).fetchone()
            brane = self._branes.get_brane(value_id)
            if row is None and latest is None and brane is None:
                return None
            if (
                row is None
                or latest is None
                or brane is None
                or latest["id"] != row["latest_event_id"]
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
        # Native canonical/projected union precedes selection and LIMIT. A missing
        # projection cannot release an active task or conceal its latest claim.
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
            SELECT {columns} FROM scheduled_current_events WHERE kind=?
        ), candidates AS (
            SELECT {", ".join(fields)} FROM canonical WHERE {predicate}
            UNION SELECT {", ".join(fields)} FROM {table} WHERE {predicate}
        ) SELECT {key} AS identity, MIN({order_key}) AS ordering FROM candidates
        GROUP BY {key}
        ORDER BY ordering {direction} NULLS FIRST, {key}"""
        values = (kind, *args, *args)
        if limit is not None:
            query += " LIMIT ?"
            values += (limit,)
        with closing(self.db.execute(query, values)) as cursor:
            yield from cursor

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
                        "state != 'deleted'" if due_at is None else "state='active' AND next_at<=?"
                    ),
                    args=() if due_at is None else (due_at,),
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
        if type(active) is not bool or type(limit) is not int or not 1 <= limit <= 100:
            raise ScheduleConflict("Invalid occurrence inventory bound.")
        where, args = [], []
        if schedule_id is not None:
            identity(schedule_id)
            where.append(
                """definition_id IN (SELECT definition_id FROM scheduled_task_definitions
                WHERE schedule_id = ?
                UNION SELECT id FROM events
                WHERE event_type = 'kernel.scheduling.definition'
                AND json_extract(payload_json, '$.schedule_id') = ?)"""
            )
            args.extend((schedule_id, schedule_id))
        if active:
            where.append("state IN ('claimed','running')")
        if turn_id is not None:
            identity(turn_id)
            where.append("turn_id = ?")
            args.append(turn_id)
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
        fields = (*value.__dataclass_fields__, "latest_event_id")
        self.db.execute(
            f"INSERT INTO {table} ({', '.join(fields)}) "
            f"VALUES ({', '.join('?' for _ in fields)}) "
            f"ON CONFLICT ({fields[0]}) DO UPDATE SET "
            + ", ".join(f"{field} = excluded.{field}" for field in fields[1:]),
            (*value.payload().values(), event_id),
        )

    link_submission = record_writes.link_submission
    conversation_deleted = record_reads.conversation_deleted
    retire_conversation = record_writes.retire_conversation

    def rebuild(self, *, scope=None):
        self._writer(scope)
        with self._atomic():
            self._rebuild(scope=scope)

    def _rebuild(self, *, scope=None):
        self._writer(scope)
        with repository_write(self, scope):
            for table in (
                "scheduled_occurrences",
                "scheduled_tasks",
                "scheduled_task_definitions",
                "scheduled_definition_metadata",
                "scheduled_turn_refs",
                "scheduled_conversation_refs",
            ):
                self.db.execute(f"DELETE FROM {table}")
        for row in self.db.execute(
            "SELECT id, event_type FROM events WHERE event_type IN (?, ?, ?) ORDER BY sequence",
            tuple(SOURCE + "." + kind for kind in ("definition", "schedule", "occurrence")),
        ):
            kind = row["event_type"].removeprefix(SOURCE + ".")
            event = self._event(row["id"], kind)
            value = dict(event.payload)
            if kind == "definition":
                identity(value["schedule_id"])
                ObjectId(value["content_object_id"])
                self._definitions.rebuild(value, scope=scope)
                with repository_write(self, scope):
                    self.db.execute(
                        "INSERT INTO scheduled_task_definitions VALUES (?, ?, ?)",
                        (row["id"], value["schedule_id"], value["content_object_id"]),
                    )
            else:
                cls = Schedule if kind == "schedule" else Occurrence
                current = cls(**value)
                table = "scheduled_tasks" if kind == "schedule" else "scheduled_occurrences"
                key = "schedule_id" if kind == "schedule" else "occurrence_id"
                previous = self.db.execute(
                    f"SELECT * FROM {table} WHERE {key} = ?", (getattr(current, key),)
                ).fetchone()
                previous = (
                    None
                    if previous is None
                    else cls(**{field: previous[field] for field in cls.__dataclass_fields__})
                )
                require_schedule_transition(current, previous)
                with repository_write(self, scope):
                    self._project(current, row["id"])
        for table, key, read in (
            ("scheduled_tasks", "schedule_id", self.get),
            ("scheduled_occurrences", "occurrence_id", self.occurrence),
        ):
            for row in self.db.execute(f"SELECT {key} FROM {table}").fetchall():
                read(row[key])
