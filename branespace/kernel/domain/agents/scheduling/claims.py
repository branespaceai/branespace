"""Existing Core occurrence admission policy over one writer's exact raw facts."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from branespace.kernel.domain.agents.scheduling.contract import utc_time
from branespace.kernel.domain.agents.scheduling.records import (
    ACTIVE_OCCURRENCES,
    Occurrence,
    Schedule,
    ScheduleConflict,
    identity,
    require_schedule_transition,
)
from branespace.kernel.domain.governance.identity import PrincipalScope


def _record(value, kind):
    if type(value) is not kind:
        raise ScheduleConflict("Schedule claim facts contain an invalid record.")
    for field in kind.__dataclass_fields__:
        item = getattr(value, field)
        if (
            type(item) is not int
            if field == "revision"
            else item is not None and type(item) is not str
        ):
            raise ScheduleConflict("Schedule claim facts contain an invalid field.")


@dataclass(frozen=True, slots=True)
class ScheduleClaimRequest:
    principal: PrincipalScope
    expected: Schedule
    next_at: str | None
    maximum: int
    already_claimed: int

    def __post_init__(self):
        _record(self.expected, Schedule)
        if type(self.principal) is not PrincipalScope or any(
            type(getattr(self.principal, name)) is not str
            for name in ("principal_id", "private_space_id")
        ):
            raise ScheduleConflict("Schedule claim requires an exact private scope.")
        if self.expected.state != "active" or self.expected.next_at is None:
            raise ScheduleConflict("Schedule claim requires an active due task.")
        if self.next_at is not None:
            if type(self.next_at) is not str:
                raise ScheduleConflict("Schedule next occurrence is invalid.")
            utc_time(self.next_at)
        if any(type(v) is not int or not 0 <= v <= 4 for v in (self.maximum, self.already_claimed)):
            raise ScheduleConflict("Invalid scheduled run capacity.")

    @property
    def occurrence_id(self):
        return str(uuid5(UUID(self.expected.definition_id), self.expected.next_at))


@dataclass(frozen=True, slots=True)
class ScheduleActiveOccurrence:
    occurrence: Occurrence
    schedule_id: str

    def __post_init__(self):
        _record(self.occurrence, Occurrence)
        if type(self.schedule_id) is not str:
            raise ScheduleConflict("Active occurrence parent is invalid.")
        identity(self.schedule_id)
        if self.occurrence.state not in ACTIVE_OCCURRENCES:
            raise ScheduleConflict("Schedule capacity facts contain an inactive occurrence.")


@dataclass(frozen=True, slots=True)
class ScheduleClaimFacts:
    request: ScheduleClaimRequest
    current: Schedule | None
    active: tuple[ScheduleActiveOccurrence, ...]
    definition_sequence: int | None
    history_cutoff: int | None
    existing_occurrence: Occurrence | None

    def __post_init__(self):
        if type(self.request) is not ScheduleClaimRequest:
            raise ScheduleConflict("Schedule claim selector is invalid.")
        if self.current is not None:
            _record(self.current, Schedule)
            if self.current.schedule_id != self.request.expected.schedule_id:
                raise ScheduleConflict("Schedule claim selected another task.")
        if self.existing_occurrence is not None:
            _record(self.existing_occurrence, Occurrence)
            if self.existing_occurrence.occurrence_id != self.request.occurrence_id:
                raise ScheduleConflict("Schedule claim collision selector differs.")
        if (
            type(self.active) is not tuple
            or len(self.active) > 100
            or any(type(item) is not ScheduleActiveOccurrence for item in self.active)
            or len({item.occurrence.occurrence_id for item in self.active}) != len(self.active)
        ):
            raise ScheduleConflict("Active occurrence facts exceed their existing inventory bound.")
        if any(
            value is not None and (type(value) is not int or value < 1)
            for value in (self.definition_sequence, self.history_cutoff)
        ):
            raise ScheduleConflict("Schedule claim history coordinate is invalid.")
        if self.current == self.request.expected and self.definition_sequence is None:
            raise ScheduleConflict("Schedule claim definition history is missing.")


@dataclass(frozen=True, slots=True)
class ScheduleClaimPlan:
    schedule: Schedule
    occurrence: Occurrence

    def __post_init__(self):
        _record(self.schedule, Schedule)
        _record(self.occurrence, Occurrence)


def plan_claim(facts):
    """Preserve busy-before-capacity precedence, exact due identity and consumed time."""
    if type(facts) is not ScheduleClaimFacts:
        raise ScheduleConflict("An exact schedule claim acquisition is required.")
    request, task = facts.request, facts.current
    if task != request.expected:
        return None
    if facts.history_cutoff is not None and facts.definition_sequence <= facts.history_cutoff:
        raise ScheduleConflict("Review and resume this restored task before starting new work.")
    if facts.existing_occurrence is not None:
        raise ScheduleConflict("This task changed. Refresh before editing.")
    busy = any(item.schedule_id == task.schedule_id for item in facts.active)
    full = request.already_claimed >= request.maximum or len(facts.active) >= 4
    reason = (
        "Previous run is still active."
        if busy
        else "All scheduled run slots are busy."
        if full
        else None
    )
    advanced = task.advance(
        next_at=request.next_at, state="active" if request.next_at else "completed"
    )
    occurrence = Occurrence(
        request.occurrence_id,
        task.definition_id,
        1,
        task.next_at,
        "skipped" if busy or full else "claimed",
        reason=reason,
    )
    require_schedule_transition(advanced, task)
    require_schedule_transition(occurrence, None)
    return ScheduleClaimPlan(advanced, occurrence)
