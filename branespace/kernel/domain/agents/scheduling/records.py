"""Canonical scheduled intent and occurrence state; no clock or storage policy."""

from dataclasses import asdict, dataclass, replace
from uuid import UUID

from .contract import utc_time

SOURCE = "kernel.scheduling"
SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID = "core.scheduled.definition_content.v1"
MAX_SCHEDULES = 100
ACTIVE_OCCURRENCES = frozenset({"claimed", "running"})
TERMINAL_OCCURRENCES = frozenset({"completed", "failed", "cancelled", "outcome_unknown", "skipped"})


class ScheduleConflict(ValueError):
    pass


class ScheduledConversationBusy(ScheduleConflict):
    """A live scheduled admission still owns the conversation being deleted."""


def identity(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ScheduleConflict("Invalid schedule identity.")
    return value


@dataclass(frozen=True, slots=True)
class Schedule:
    schedule_id: str
    revision: int
    definition_id: str
    state: str
    next_at: str | None
    conversation_id: str | None = None
    reason: str | None = None

    def __post_init__(self):
        identity(self.schedule_id)
        identity(self.definition_id)
        if self.conversation_id is not None:
            identity(self.conversation_id)
        if type(self.revision) is not int or self.revision < 1:
            raise ScheduleConflict("Invalid schedule revision.")
        if self.state not in {"active", "paused", "completed", "missed", "deleted"}:
            raise ScheduleConflict("Invalid schedule state.")
        if self.next_at is not None:
            utc_time(self.next_at)
        if self.state == "active" and self.next_at is None:
            raise ScheduleConflict("An active schedule must have a future occurrence.")

    def payload(self):
        return asdict(self)

    def advance(self, **changes):
        if self.state == "deleted":
            raise ScheduleConflict("This schedule was deleted.")
        return replace(self, revision=self.revision + 1, **changes)


@dataclass(frozen=True, slots=True)
class Occurrence:
    occurrence_id: str
    definition_id: str
    revision: int
    due_at: str
    state: str
    session_id: str | None = None
    turn_id: str | None = None
    reason: str | None = None

    def __post_init__(self):
        for value in (self.occurrence_id, self.definition_id, self.session_id, self.turn_id):
            if value is not None:
                identity(value)
        if type(self.revision) is not int or self.revision < 1:
            raise ScheduleConflict("Invalid occurrence revision.")
        utc_time(self.due_at)
        if self.state not in ACTIVE_OCCURRENCES | TERMINAL_OCCURRENCES:
            raise ScheduleConflict("Invalid occurrence state.")
        if self.turn_id is not None and self.session_id is None:
            raise ScheduleConflict("A scheduled turn requires its conversation.")

    def payload(self):
        return asdict(self)

    def advance(self, **changes):
        if self.state in TERMINAL_OCCURRENCES:
            raise ScheduleConflict("This occurrence is already settled.")
        return replace(self, revision=self.revision + 1, **changes)


def require_schedule_transition(value, previous):
    """Use the same revision/custody rules for new writes and canonical replay."""
    if type(value) not in (Schedule, Occurrence):
        raise ScheduleConflict("Invalid schedule record.")
    if value.revision != (1 if previous is None else previous.revision + 1):
        raise ScheduleConflict("Schedule revision history is invalid.")
    if previous is None:
        if type(value) is Occurrence and value.state not in {"claimed", "skipped"}:
            raise ScheduleConflict("Occurrence must begin with admission or a skipped time.")
        return
    is_schedule = type(value) is Schedule
    if type(previous) is not type(value) or previous.state in (
        {"deleted"} if is_schedule else TERMINAL_OCCURRENCES
    ):
        raise ScheduleConflict("This schedule record is already settled.")
    if not is_schedule and (
        (value.occurrence_id, value.definition_id, value.due_at)
        != (previous.occurrence_id, previous.definition_id, previous.due_at)
        or (previous.session_id is not None and value.session_id != previous.session_id)
        or (previous.turn_id is not None and value.turn_id != previous.turn_id)
        or (previous.state == "running" and value.state == "claimed")
    ):
        raise ScheduleConflict("Occurrence custody cannot change.")


def after_conversation_deletion(task, *, conversation_mode, active_occurrence):
    """Deletion cannot redirect a reuse task or alter an occurrence's outcome."""
    if conversation_mode != "reuse":
        return task
    if active_occurrence:
        raise ScheduledConversationBusy("A scheduled occurrence still owns this conversation.")
    if task.state not in {"active", "paused"}:
        return task
    return task.advance(
        state="paused",
        reason="Conversation deleted. Edit and save this task to start a new conversation.",
    )
