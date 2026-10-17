"""Typed schedule-owned metadata shared by admission and storage adapters."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.scheduling.contract import recurrence
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict


@dataclass(frozen=True, slots=True)
class ScheduleMetadata:
    title: str
    provider_id: str
    conversation_mode: str
    family: str
    frequency: str
    timezone: str
    hour: int
    minute: int
    weekday: int
    monthday: int
    once_at: str

    def __post_init__(self):
        for name, bound in (("title", 160), ("provider_id", 255), ("timezone", 100)):
            value = getattr(self, name)
            if (
                not isinstance(value, str)
                or not 1 <= len(value) <= bound
                or not value.strip()
                or "\x00" in value
            ):
                raise ScheduleConflict("Invalid scheduled " + name + ".")
        if not isinstance(self.conversation_mode, str) or not isinstance(self.family, str):
            raise ScheduleConflict("Invalid scheduled execution selection.")
        if self.conversation_mode not in {"new", "reuse"} or self.family not in {
            "ordinary",
            "function_tools",
            "routing",
        }:
            raise ScheduleConflict("Invalid scheduled execution selection.")
        if not isinstance(self.frequency, str):
            raise ScheduleConflict("Invalid recurrence frequency.")
        recurrence(self.rule())

    def rule(self):
        return {
            field: getattr(self, field)
            for field in (
                "frequency",
                "timezone",
                "hour",
                "minute",
                "weekday",
                "monthday",
                "once_at",
            )
        }

    def payload(self, submission):
        return dict(
            title=self.title,
            provider_id=self.provider_id,
            conversation_mode=self.conversation_mode,
            family=self.family,
            rule=self.rule(),
            submission=submission,
        )

    @classmethod
    def from_definition(cls, value):
        if (
            not isinstance(value, Mapping)
            or set(value)
            != {"title", "provider_id", "conversation_mode", "family", "rule", "submission"}
            or not isinstance(value["submission"], Mapping)
        ):
            raise ScheduleConflict("Invalid scheduled task fields.")
        if not isinstance(value["rule"], Mapping) or not isinstance(
            value["rule"].get("frequency"), str
        ):
            raise ScheduleConflict("Invalid recurrence fields.")
        return cls(
            title=value["title"],
            provider_id=value["provider_id"],
            conversation_mode=value["conversation_mode"],
            family=value["family"],
            **dict(recurrence(value["rule"])),
        )
