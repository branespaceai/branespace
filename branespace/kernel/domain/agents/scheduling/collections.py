"""Detached schedule collection facts for one caller-owned private observation."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.scheduling.contract import utc_time
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    Occurrence,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True)
class ScheduleWorkAvailability:
    """Advisory presence only; selected work requires ordinary fresh authority."""

    due: bool
    active: bool

    def __post_init__(self):
        if type(self.due) is not bool or type(self.active) is not bool:
            raise ScheduleConflict("Scheduler availability facts are invalid.")


@dataclass(frozen=True, slots=True)
class ScheduleCollectionRequest:
    """Snapshot, or current-history due work after proving all candidate graphs."""

    principal: PrincipalScope
    due_at: str | None = None
    occurrence_limit: int = 20

    def __post_init__(self):
        if type(self.principal) is not PrincipalScope:
            raise ScheduleConflict("Schedule collection requires an exact private scope.")
        if self.due_at is not None:
            utc_time(self.due_at)
        if type(self.occurrence_limit) is not int or not 0 <= self.occurrence_limit <= 20:
            raise ScheduleConflict("Schedule collection occurrence bound is invalid.")


@dataclass(frozen=True, slots=True)
class ScheduleOccurrenceFacts:
    occurrence: Occurrence
    definition_event_sequence: int
    conversation_deleted: bool

    def __post_init__(self):
        if (
            type(self.occurrence) is not Occurrence
            or type(self.definition_event_sequence) is not int
            or self.definition_event_sequence < 1
            or type(self.conversation_deleted) is not bool
        ):
            raise ScheduleConflict("Schedule occurrence collection facts are invalid.")


@dataclass(frozen=True, slots=True)
class ScheduleInspectionFacts:
    schedule: Schedule
    definition: Mapping
    definition_event_sequence: int
    occurrences: tuple[ScheduleOccurrenceFacts, ...]

    def __post_init__(self):
        if (
            type(self.schedule) is not Schedule
            or not isinstance(self.definition, Mapping)
            or type(self.definition_event_sequence) is not int
            or self.definition_event_sequence < 1
            or type(self.occurrences) is not tuple
            or any(type(item) is not ScheduleOccurrenceFacts for item in self.occurrences)
        ):
            raise ScheduleConflict("Schedule inspection collection facts are invalid.")
        object.__setattr__(self, "definition", freeze_json_like(self.definition))


@dataclass(frozen=True, slots=True)
class ScheduleCollectionFacts:
    request: ScheduleCollectionRequest
    schedules: tuple[ScheduleInspectionFacts, ...]
    history_cutoff_sequence: int | None

    def __post_init__(self):
        if (
            type(self.request) is not ScheduleCollectionRequest
            or type(self.schedules) is not tuple
            or any(type(item) is not ScheduleInspectionFacts for item in self.schedules)
            or len(self.schedules) > MAX_SCHEDULES
            or any(len(item.occurrences) > self.request.occurrence_limit for item in self.schedules)
        ):
            raise ScheduleConflict("Schedule collection exceeds its admitted count bounds.")
        if self.history_cutoff_sequence is not None and (
            type(self.history_cutoff_sequence) is not int or self.history_cutoff_sequence < 1
        ):
            raise ScheduleConflict("Schedule history boundary is invalid.")

    def definition_is_current(self, sequence):
        """Presentation/selection computation only; never substitutes writer admission."""
        return self.history_cutoff_sequence is None or sequence > self.history_cutoff_sequence
