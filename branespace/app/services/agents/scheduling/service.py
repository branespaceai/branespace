"""Event-backed schedule management and transactional occurrence reservations."""

from contextlib import contextmanager
from datetime import UTC, datetime

from branespace.app.services.agents.scheduling.claims import claim_due
from branespace.app.services.agents.scheduling.storage import schedule_session
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    ScheduleConflict,
    identity,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible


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

    def work_availability(self):
        return self.execution.provider.scheduler_work_availability(due_at=timestamp(self.clock()))

    def snapshot(self):
        with self.transaction(readonly=True) as store:
            collection = store.read_collection()
        return [
            dict(
                **item.schedule.payload(),
                definition=to_json_compatible(item.definition),
                requires_review=not collection.definition_is_current(
                    item.definition_event_sequence
                ),
                occurrences=[
                    dict(
                        child.occurrence.payload(),
                        historical=not collection.definition_is_current(
                            child.definition_event_sequence
                        ),
                        conversation_deleted=child.conversation_deleted,
                    )
                    for child in item.occurrences
                ],
            )
            for item in collection.schedules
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
        with self.transaction(readonly=True) as store:
            active = store.occurrences(active=True)
        if active:
            with self.transaction() as store:
                for occurrence in active:
                    if store.occurrence(occurrence.occurrence_id) == occurrence:
                        self._settle(
                            store, occurrence, "outcome_unknown", "Core restarted during this run."
                        )
        self.advance_missed()

    def advance_missed(self):
        now = timestamp(self.clock())
        with self.transaction(readonly=True) as store:
            collection = store.read_collection(due_at=now, occurrence_limit=0)
            if not collection.schedules:
                return
            session = store.context.session
            history = session.require_observed_history(session.admitted_history)
        for item in collection.schedules:
            try:
                self._advance(
                    item.schedule, item.definition, now, missed=True, expected_history=history
                )
            except ScheduleConflict:
                # A concurrent edit or pause owns the newer revision.
                continue
            except Exception:
                self._pause_unavailable(item.schedule, expected_history=history)

    def _pause_unavailable(self, task, *, expected_history=None):
        with self.transaction() as store:
            if expected_history is not None:
                store.context.session.require_observed_history(expected_history)
            if store.get(task.schedule_id) == task:
                store.put(
                    task.advance(
                        state="paused",
                        reason="Scheduling provider is unavailable. Review this task.",
                    ),
                    previous=task,
                )

    def _advance(self, task, definition, after, *, missed=False, expected_history):
        due = self.planner.next(definition["provider_id"], definition["rule"], after)
        with self.transaction() as store:
            store.context.session.require_observed_history(expected_history)
            return store.put(
                task.advance(
                    next_at=due,
                    state="active" if due else "missed" if missed else "completed",
                    reason="Missed while Branespace was stopped or asleep." if missed else None,
                ),
                previous=task,
            )

    def claim_due(self, *, maximum=4):
        return claim_due(self, maximum=maximum)

    def bind_session(self, occurrence, session_id):
        with self.transaction() as store:
            current = store.occurrence(occurrence.occurrence_id)
            if current != occurrence or current.state != "claimed":
                raise ScheduleConflict("Scheduled admission is no longer current.")
            value = store.put(current.advance(session_id=identity(session_id)), previous=current)
            task = store.schedule_for_definition(current.definition_id)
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
        terminal = {"completed", "failed", "cancelled", "outcome_unknown"}
        with self.transaction(readonly=True) as store:
            candidates = tuple(
                value
                for value in store.occurrences(active=True)
                if value.turn_id is not None
                and (turn := store.turn(value.turn_id)) is not None
                and turn.state in terminal
            )
        if not candidates:
            return
        with self.transaction() as store:
            for value in candidates:
                if store.occurrence(value.occurrence_id) != value:
                    continue
                turn = store.turn(value.turn_id)
                if turn and turn.state in terminal:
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
