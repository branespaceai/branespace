"""Normalized projections; canonical events fence every current read and write."""

import hashlib
import json
from uuid import UUID, uuid5

from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.scheduling.records import (
    SOURCE,
    Occurrence,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType


class SQLiteScheduleStore:
    def __init__(self, connection):
        self.db = connection
        self.events = SQLiteEventStore(connection)

    def _writer(self):
        if not self.db.in_transaction:
            raise ScheduleConflict("A schedule writer transaction is required.")

    def _event(self, event_id, kind):
        event = self.events.get_event(event_id)
        if (
            event is None
            or event.source != SOURCE
            or event.event_type != SOURCE + "." + kind
            or event.actor_id != "local.node.operator"
        ):
            raise ScheduleConflict("Schedule projection does not match canonical state.")
        return event

    def definition(self, definition_id):
        row = self.db.execute(
            "SELECT * FROM scheduled_task_definitions WHERE definition_id = ?", (definition_id,)
        ).fetchone()
        if row is None:
            raise ScheduleConflict("Schedule definition is unavailable.")
        value = dict(schedule_id=row["schedule_id"], content_object_id=row["content_object_id"])
        if self._event(definition_id, "definition").payload != value:
            raise ScheduleConflict("Schedule definition does not match canonical state.")
        return value

    def define(self, schedule_id, content_object_id):
        self._writer()
        value = dict(schedule_id=schedule_id, content_object_id=content_object_id)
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

    def _get(self, identity, cls, table, key, kind):
        row = self.db.execute(f"SELECT * FROM {table} WHERE {key} = ?", (identity,)).fetchone()
        if row is None:
            return None
        latest = self.db.execute(
            f"SELECT id FROM events WHERE source = 'kernel.scheduling' AND event_type = ? "
            f"AND json_extract(payload_json, '$.{key}') = ? ORDER BY sequence DESC LIMIT 1",
            (SOURCE + "." + kind, identity),
        ).fetchone()
        if latest is None or latest[0] != row["latest_event_id"]:
            raise ScheduleConflict("Schedule projection does not match the latest canonical event.")
        value = cls(**{field: row[field] for field in cls.__dataclass_fields__})
        if self._event(row["latest_event_id"], kind).payload != value.payload():
            raise ScheduleConflict("Schedule projection does not match canonical state.")
        self.definition(value.definition_id)
        return value

    def get(self, schedule_id):
        return self._get(schedule_id, Schedule, "scheduled_tasks", "schedule_id", "schedule")

    def occurrence(self, occurrence_id):
        return self._get(
            occurrence_id, Occurrence, "scheduled_occurrences", "occurrence_id", "occurrence"
        )

    def list(self):
        return tuple(
            self.get(row[0])
            for row in self.db.execute(
                "SELECT schedule_id FROM scheduled_tasks WHERE state != 'deleted' ORDER BY next_at, schedule_id"
            ).fetchall()
        )

    def occurrences(self, schedule_id=None, *, active=False, limit=100):
        where, args = [], []
        if schedule_id is not None:
            where.append("d.schedule_id = ?")
            args.append(schedule_id)
        if active:
            where.append("o.state IN ('claimed', 'running')")
        query = (
            "SELECT o.occurrence_id FROM scheduled_occurrences o "
            "JOIN scheduled_task_definitions d ON d.definition_id = o.definition_id"
        )
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY o.due_at DESC, o.occurrence_id LIMIT ?"
        args.append(limit)
        return tuple(self.occurrence(row[0]) for row in self.db.execute(query, args).fetchall())

    def put(self, value, *, previous=None):
        self._writer()
        is_schedule = type(value) is Schedule
        kind = "schedule" if is_schedule else "occurrence"
        key = "schedule_id" if is_schedule else "occurrence_id"
        identity = getattr(value, key)
        current = self.get(identity) if is_schedule else self.occurrence(identity)
        if current != previous or value.revision != (
            1 if previous is None else previous.revision + 1
        ):
            raise ScheduleConflict("This task changed. Refresh before editing.")
        definition = self.definition(value.definition_id)
        if is_schedule and definition["schedule_id"] != identity:
            raise ScheduleConflict("Schedule definition belongs to another task.")
        event = self.events.append(
            event_type=SOURCE + "." + kind,
            actor_id="local.node.operator",
            source=SOURCE,
            payload=value.payload(),
        )
        if previous is None:
            SQLiteBraneStore(self.db).create_brane(
                brane_id=identity,
                brane_type="core.scheduled." + kind + ".v1",
                source_event_id=event.id,
            )
        if is_schedule and (previous is None or value.definition_id != previous.definition_id):
            self._relate(
                identity,
                "definition:" + value.definition_id,
                "content",
                definition["content_object_id"],
                event.id,
                object_target=True,
            )
        if not is_schedule:
            if previous is None:
                self._relate(identity, "schedule", "schedule", definition["schedule_id"], event.id)
            for role in ("session_id", "turn_id"):
                target = getattr(value, role)
                if target is not None and (previous is None or getattr(previous, role) != target):
                    self._relate(identity, role, role.removesuffix("_id"), target, event.id)
        self._project(value, event.id)
        return value

    def _relate(self, identity, name, role, target, event_id, *, object_target=False):
        SQLiteRelationStore(self.db).create_relation(
            relation_id=str(uuid5(UUID(identity), name)),
            relation_type="core.scheduled." + role,
            source_event_id=event_id,
            participants=(
                RelationParticipant("source", RelationTargetType.BRANE, identity, 1),
                RelationParticipant(
                    role,
                    RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                    target,
                    2,
                ),
            ),
        )

    def _project(self, value, event_id):
        table = "scheduled_tasks" if type(value) is Schedule else "scheduled_occurrences"
        fields = (*value.__dataclass_fields__, "latest_event_id")
        self.db.execute(
            f"INSERT OR REPLACE INTO {table} ({', '.join(fields)}) "
            f"VALUES ({', '.join('?' for _ in fields)})",
            (*value.payload().values(), event_id),
        )

    def link_submission(self, session_id, key, turn_id):
        if key.startswith("routed-turn-"):
            routing = SQLiteRoutingAttemptStore(self.db).get(key.removeprefix("routed-turn-"))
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
            (value,) = matches
        elif key.startswith("scheduled-"):
            value = self.occurrence(key.removeprefix("scheduled-"))
        else:
            return
        if value is None or value.state != "claimed" or value.session_id != session_id:
            raise ScheduleConflict("Scheduled admission is no longer current.")
        self.put(value.advance(state="running", turn_id=turn_id), previous=value)

    def rebuild(self):
        self._writer()
        for table in ("scheduled_occurrences", "scheduled_tasks", "scheduled_task_definitions"):
            self.db.execute(f"DELETE FROM {table}")
        for row in self.db.execute(
            "SELECT id, event_type, payload_json FROM events WHERE source = ? ORDER BY sequence",
            (SOURCE,),
        ).fetchall():
            value = json.loads(row["payload_json"])
            kind = row["event_type"].removeprefix(SOURCE + ".")
            if kind == "definition":
                self.db.execute(
                    "INSERT INTO scheduled_task_definitions VALUES (?, ?, ?)",
                    (row["id"], value["schedule_id"], value["content_object_id"]),
                )
            elif kind in {"schedule", "occurrence"}:
                self._project((Schedule if kind == "schedule" else Occurrence)(**value), row["id"])
