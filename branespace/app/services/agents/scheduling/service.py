"""Event-backed schedule management and transactional occurrence reservations."""

import json
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid5

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.scheduling.store import SQLiteScheduleStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.scheduling.contract import recurrence, timestamp
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    Occurrence,
    Schedule,
    ScheduleConflict,
    identity,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId


class ScheduledTasks:
    def __init__(self, home, planner, *, clock=lambda: datetime.now(UTC)):
        self.home, self.planner, self.clock = home, planner, clock
        self.objects = LocalObjectStore(root=home / "objects")

    @contextmanager
    def transaction(self):
        with (
            closing(connect_database(database_path(self.home))) as db,
            SQLiteUnitOfWork(db).transaction(),
        ):
            yield SQLiteScheduleStore(db)

    def definition(self, definition_id):
        with self.transaction() as store:
            value = store.definition(definition_id)
        raw = self.objects.get_bounded(ObjectId(value["content_object_id"]), max_bytes=65_536)
        if raw is None:
            raise ScheduleConflict("Scheduled instructions are unavailable.")
        return json.loads(raw)

    def snapshot(self):
        with self.transaction() as store:
            records = store.list()
            history = {
                r.schedule_id: [o.payload() for o in store.occurrences(r.schedule_id, limit=20)]
                for r in records
            }
        return [
            dict(
                **r.payload(),
                definition=self.definition(r.definition_id),
                occurrences=history[r.schedule_id],
            )
            for r in records
        ]

    def save(self, *, schedule_id, expected_revision, definition, active):
        identity(schedule_id)
        if type(expected_revision) is not int or expected_revision < 0 or type(active) is not bool:
            raise ScheduleConflict("Invalid schedule revision or activation.")
        self._validate_definition(definition)
        raw = canonical_json_bytes(definition)
        if len(raw) > 65_536:
            raise ScheduleConflict("Scheduled instructions are too large.")
        due = self.planner.next(
            definition["provider_id"], definition["rule"], timestamp(self.clock())
        )
        if active and due is None:
            raise ScheduleConflict("Choose a future scheduled time.")
        object_id = self.objects.put(raw).object_id.value
        with self.transaction() as store:
            previous = store.get(schedule_id)
            if (0 if previous is None else previous.revision) != expected_revision:
                raise ScheduleConflict("This task changed. Refresh before saving.")
            if previous is not None and previous.state == "deleted":
                raise ScheduleConflict("This task was deleted.")
            if previous is None and len(store.list()) >= MAX_SCHEDULES:
                raise ScheduleConflict("At most 100 scheduled tasks are supported.")
            if store.occurrences(schedule_id, active=True):
                raise ScheduleConflict("Wait for this task's current run before editing it.")
            definition_id = store.define(schedule_id, object_id)
            store.put(
                Schedule(
                    schedule_id,
                    expected_revision + 1,
                    definition_id,
                    "active" if active else "paused",
                    due,
                    None if previous is None else previous.conversation_id,
                ),
                previous=previous,
            )
        return self.snapshot()

    @staticmethod
    def _validate_definition(value):
        if set(value) != {
            "title",
            "provider_id",
            "rule",
            "conversation_mode",
            "family",
            "submission",
        }:
            raise ScheduleConflict("Invalid scheduled task fields.")
        if not isinstance(value["title"], str) or not 1 <= len(value["title"].strip()) <= 160:
            raise ScheduleConflict("A task title is required (up to 160 characters).")
        if value["conversation_mode"] not in {"new", "reuse"} or value["family"] not in {
            "ordinary",
            "function_tools",
            "routing",
        }:
            raise ScheduleConflict("Invalid scheduled execution selection.")
        if not isinstance(value["provider_id"], str) or not 1 <= len(value["provider_id"]) <= 255:
            raise ScheduleConflict("A scheduling provider is required.")
        recurrence(value["rule"])
        submission = value["submission"]
        text = "\n".join(block["text"] for block in submission["goal"])
        if not text.strip() or len(text.encode()) > 16_384:
            raise ScheduleConflict("Instructions must contain 1 to 16,384 UTF-8 bytes.")
        if submission.get("attachments") or submission.get("sequential_preset_id"):
            raise ScheduleConflict(
                "Choose Basic Inference, a function-tool Agent, or a Router Profile."
            )

    def control(self, *, schedule_id, expected_revision, action):
        with self.transaction() as store:
            previous = store.get(identity(schedule_id))
            if (
                previous is None
                or previous.revision != expected_revision
                or previous.state == "deleted"
            ):
                raise ScheduleConflict("This task changed. Refresh before continuing.")
        due = previous.next_at
        if action == "resume":
            definition = self.definition(previous.definition_id)
            due = self.planner.next(
                definition["provider_id"], definition["rule"], timestamp(self.clock())
            )
            if due is None:
                raise ScheduleConflict(
                    "This one-time schedule has expired. Edit its date to run again."
                )
        elif action not in {"pause", "delete"}:
            raise ScheduleConflict("Unsupported schedule action.")
        with self.transaction() as store:
            if store.occurrences(schedule_id, active=True) and action in {"resume", "delete"}:
                raise ScheduleConflict("Wait for this task's active run before continuing.")
            store.put(
                previous.advance(
                    state={"pause": "paused", "delete": "deleted", "resume": "active"}[action],
                    next_at=due,
                    reason=None,
                ),
                previous=previous,
            )
        return self.snapshot()

    def recover(self):
        # No persisted presentation or dispatch credential is revived after Core
        # restart. Reconciliation may prove success, but never resubmits a claim.
        with self.transaction() as store:
            for occurrence in store.occurrences(active=True):
                self._settle(
                    store, occurrence, "outcome_unknown", "Core restarted during this run."
                )
        self.advance_missed()

    def advance_missed(self):
        now = timestamp(self.clock())
        with self.transaction() as store:
            tasks = store.list()
        for task in tasks:
            if task.state == "active" and task.next_at <= now:
                try:
                    self._advance(task, now, missed=True)
                except ScheduleConflict:
                    # A concurrent edit or pause owns the newer revision.
                    continue
                except Exception:
                    self._pause_unavailable(task)

    def _pause_unavailable(self, task):
        with self.transaction() as store:
            if store.get(task.schedule_id) == task:
                store.put(
                    task.advance(
                        state="paused",
                        reason="Scheduling provider is unavailable. Review this task.",
                    ),
                    previous=task,
                )

    def _advance(self, task, after, *, missed=False):
        definition = self.definition(task.definition_id)
        due = self.planner.next(definition["provider_id"], definition["rule"], after)
        with self.transaction() as store:
            return store.put(
                task.advance(
                    next_at=due,
                    state="active" if due else "missed" if missed else "completed",
                    reason="Missed while Branespace was stopped or asleep." if missed else None,
                ),
                previous=task,
            )

    def claim_due(self, *, maximum=4):
        now = timestamp(self.clock())
        with self.transaction() as store:
            tasks = store.list()
        claims = []
        for task in tasks:
            if task.state != "active" or task.next_at > now:
                continue
            definition = self.definition(task.definition_id)
            try:
                due = self.planner.next(definition["provider_id"], definition["rule"], now)
                with self.transaction() as store:
                    if store.get(task.schedule_id) != task:
                        continue
                    busy = bool(store.occurrences(task.schedule_id, active=True))
                    full = len(claims) >= maximum
                    reason = (
                        "Previous run is still active."
                        if busy
                        else "All scheduled run slots are busy."
                        if full
                        else None
                    )
                    # The time is consumed in the same transaction as reservation.
                    store.put(
                        task.advance(next_at=due, state="active" if due else "completed"),
                        previous=task,
                    )
                    occurrence = Occurrence(
                        str(uuid5(UUID(task.definition_id), task.next_at)),
                        task.definition_id,
                        1,
                        task.next_at,
                        "skipped" if busy or full else "claimed",
                        reason=reason,
                    )
                    store.put(occurrence)
                    if not busy and not full:
                        claims.append(occurrence)
            except Exception:
                self._pause_unavailable(task)
        return claims

    def bind_session(self, occurrence, session_id):
        with self.transaction() as store:
            current = store.occurrence(occurrence.occurrence_id)
            if current != occurrence or current.state != "claimed":
                raise ScheduleConflict("Scheduled admission is no longer current.")
            value = store.put(current.advance(session_id=identity(session_id)), previous=current)
            schedule_id = store.definition(current.definition_id)["schedule_id"]
            task = store.get(schedule_id)
            store.put(task.advance(conversation_id=session_id), previous=task)
            return value

    def acknowledge(self, occurrence_id, turn_id):
        with self.transaction() as store:
            current = store.occurrence(occurrence_id)
            if current is not None and current.state == "running" and current.turn_id == turn_id:
                return current
            if current is None or current.state != "claimed" or current.session_id is None:
                raise ScheduleConflict("Scheduled admission is no longer current.")
            turn = SQLiteAgentSessionTurnStore(store.db).get(turn_id)
            if turn is None or turn.session_id != current.session_id:
                raise ScheduleConflict("Scheduled turn does not match its conversation.")
            return store.put(current.advance(state="running", turn_id=turn_id), previous=current)

    def fail(self, occurrence_id, reason="Run admission needs review."):
        with self.transaction() as store:
            value = store.occurrence(occurrence_id)
            if value is not None and value.state in {"claimed", "running"}:
                self._settle(store, value, "outcome_unknown", reason)

    def reconcile(self):
        with self.transaction() as store:
            for value in store.occurrences(active=True):
                if value.turn_id is None:
                    continue
                turn = SQLiteAgentSessionTurnStore(store.db).get(value.turn_id)
                if turn and turn.state in {"completed", "failed", "cancelled", "outcome_unknown"}:
                    self._settle(
                        store,
                        value,
                        turn.state,
                        None if turn.state == "completed" else "Previous run needs review.",
                    )

    def _settle(self, store, occurrence, state, reason):
        store.put(occurrence.advance(state=state, reason=reason), previous=occurrence)
        if state != "completed":
            task = store.get(store.definition(occurrence.definition_id)["schedule_id"])
            if task is not None and task.state != "deleted":
                store.put(task.advance(state="paused", reason=reason), previous=task)
