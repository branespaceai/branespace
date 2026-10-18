"""Event-backed schedule management and transactional occurrence reservations."""

from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid5

from branespace.app.services.agents.scheduling.storage import schedule_session
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    Occurrence,
    ScheduleConflict,
    identity,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class ScheduledTasks:
    def __init__(self, home, planner, *, execution, clock=lambda: datetime.now(UTC)):
        self.home, self.planner, self.clock = home, planner, clock
        self.execution = execution

    @contextmanager
    def transaction(self, *, readonly=False):
        with schedule_session(self.execution, readonly=readonly) as store:
            yield store

    def definition(self, definition_id):
        with self.transaction(readonly=True) as store:
            return store.definition_content(definition_id)

    def snapshot(self):
        with self.transaction(readonly=True) as store:
            records = store.list()
            return [
                dict(
                    **r.payload(),
                    definition=store.definition_content(r.definition_id),
                    requires_review=not store.definition_is_current(r.definition_id),
                    occurrences=[
                        dict(
                            o.payload(),
                            historical=not store.definition_is_current(o.definition_id),
                            conversation_deleted=(
                                o.session_id is not None
                                and store.conversation_deleted(o.session_id)
                            ),
                        )
                        for o in store.occurrences(r.schedule_id, limit=20)
                    ],
                )
                for r in records
            ]

    def save(self, *, schedule_id, expected_revision, definition, active):
        identity(schedule_id)
        if type(expected_revision) is not int or expected_revision < 0 or type(active) is not bool:
            raise ScheduleConflict("Invalid schedule revision or activation.")
        self._validate_definition(definition)
        with self.transaction(readonly=True) as store:
            store.get(schedule_id)
        raw = canonical_json_bytes(definition)
        if len(raw) > 65_536:
            raise ScheduleConflict("Scheduled instructions are too large.")
        due = self.planner.next(
            definition["provider_id"], definition["rule"], timestamp(self.clock())
        )
        if active and due is None:
            raise ScheduleConflict("Choose a future scheduled time.")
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
            store.save(
                schedule_id,
                raw,
                state="active" if active else "paused",
                next_at=due,
                previous=previous,
            )
        return self.snapshot()

    @staticmethod
    def _validate_definition(value):
        ScheduleMetadata.from_definition(value)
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
            if (
                action == "resume"
                and definition["conversation_mode"] == "reuse"
                and previous.conversation_id is not None
                and store.conversation_deleted(previous.conversation_id)
            ):
                raise ScheduleConflict("Edit and save this task to start a new conversation.")
            if store.occurrences(schedule_id, active=True) and action in {"resume", "delete"}:
                raise ScheduleConflict("Wait for this task's active run before continuing.")
            if action == "resume" and not store.definition_is_current(previous.definition_id):
                store.save(
                    schedule_id,
                    canonical_json_bytes(definition),
                    state="active",
                    next_at=due,
                    previous=previous,
                )
            else:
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
            tasks = tuple(t for t in store.list() if store.definition_is_current(t.definition_id))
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
        if type(maximum) is not int or not 0 <= maximum <= 4:
            raise ScheduleConflict("Invalid scheduled run capacity.")
        now = timestamp(self.clock())
        with self.transaction() as store:
            tasks = tuple(t for t in store.list() if store.definition_is_current(t.definition_id))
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
                    full = len(claims) >= maximum or len(store.occurrences(active=True)) >= 4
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
            if current is not None and not store.definition_is_current(current.definition_id):
                raise ScheduleConflict("This occurrence belongs to restored history.")
            if current is not None and current.state == "running" and current.turn_id == turn_id:
                return current
            if current is None or current.state != "claimed" or current.session_id is None:
                raise ScheduleConflict("Scheduled admission is no longer current.")
            turn = store.turn(turn_id)
            if turn is None or turn.conversation_id != current.session_id:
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
                turn = store.turn(value.turn_id)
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
