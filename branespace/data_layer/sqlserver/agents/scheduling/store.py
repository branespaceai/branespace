"""SQLServer schedule projections validated against canonical occurrence facts."""

import hashlib
from contextlib import closing, contextmanager
from uuid import UUID, uuid5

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
from branespace.kernel.domain.substrate.objects import ObjectId, structured_content_identity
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

    def _event(self, event_id, kind):
        event = self.events.get_event(event_id)
        if (
            event is None
            or event.source != SOURCE
            or event.event_type != SOURCE + "." + kind
            or (event.actor_id != "local.node.operator")
        ):
            raise ScheduleConflict("Schedule canonical authority is invalid.")
        return event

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

    def definition_content(self, definition_id):
        with self._snapshot():
            return self._definitions.read(self.definition(definition_id))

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

    def get(self, schedule_id):
        return self._get(schedule_id, Schedule, "scheduled_tasks", "schedule_id", "schedule")

    def occurrence(self, occurrence_id):
        return self._get(
            occurrence_id, Occurrence, "scheduled_occurrences", "occurrence_id", "occurrence"
        )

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

    def _current_intake(self, events, rows):
        identities = dict.fromkeys(
            [
                e.payload.get("occurrence_id")
                for e in events
                if e.event_type == SOURCE + ".occurrence"
            ]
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
        self._branes.create_brane(
            brane_id=value_id, brane_type=brane_type, source_event_id=creation.id
        )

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
            or (relation.schema_version != 1)
            or (relation.weight != 1.0)
        ):
            raise ScheduleConflict("Schedule relation does not match canonical state.")
        event = self._event(relation.source_event_id, "schedule" if is_schedule else "occurrence")
        if (
            event.payload.get(key) != value_id
            or event.payload.get("definition_id") != value.definition_id
            or (name in {"session_id", "turn_id"} and event.payload.get(name) != target)
        ):
            raise ScheduleConflict("Schedule relation provenance is invalid.")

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
                + hashlib.sha256(
                    canonical_json_bytes("scheduled-" + item.occurrence_id)
                ).hexdigest()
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

    def conversation_deleted(self, session_id):
        with self._snapshot():
            return self._references.conversation(session_id)["deletion_event_id"] is not None

    def retire_conversation(self, session_id, deletion_event_id, *, scope):
        self._writer(scope)
        if any(value.session_id == session_id for value in self.occurrences(active=True)):
            raise ScheduledConversationBusy("A scheduled occurrence still owns this conversation.")
        with repository_write(self, scope):
            self._references.retire(session_id, deletion_event_id)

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
