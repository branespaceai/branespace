"""Provider-neutral, pure calendar calculation; contains no execution authority."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from branespace.kernel.domain.substrate.json_values import freeze_json_like

CAPABILITY = "schedule.next"
CONTRACT_ID = "schedule.next.v1"
STEWARD = "ai.branespace.core.tools"
CONTRACT_DIGEST = "sha256:c6f55b4b4643a5eb5c36b4c2206799a7960ff018e34686747d66996ec356df31"
FREQUENCIES = frozenset({"once", "hourly", "daily", "weekly", "monthly"})


def utc_time(value):
    if not isinstance(value, str) or len(value) != 20:
        raise ValueError("A UTC timestamp with second precision is required.")
    result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if result.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("Invalid UTC timestamp.")
    return result


def timestamp(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("An aware datetime is required.")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def recurrence(value):
    fields = {"frequency", "timezone", "hour", "minute", "weekday", "monthday", "once_at"}
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError("Invalid recurrence fields.")
    if value["frequency"] not in FREQUENCIES:
        raise ValueError("Unsupported recurrence frequency.")
    if (
        not isinstance(value["timezone"], str)
        or not 1 <= len(value["timezone"]) <= 100
        or value["timezone"] != value["timezone"].strip()
    ):
        raise ValueError("An IANA timezone is required.")
    for field, lower, upper in (
        ("hour", 0, 23),
        ("minute", 0, 59),
        ("weekday", 0, 6),
        ("monthday", 1, 31),
    ):
        if type(value[field]) is not int or not lower <= value[field] <= upper:
            raise ValueError("Invalid recurrence calendar value.")
    if value["frequency"] == "once":
        utc_time(value["once_at"])
    elif value["once_at"] != "":
        raise ValueError("Recurring schedules cannot carry a one-time date.")
    return freeze_json_like(dict(value))


@dataclass(frozen=True, slots=True)
class ScheduleNextRequest:
    rule: Mapping
    after: str

    def __post_init__(self):
        object.__setattr__(self, "rule", recurrence(self.rule))
        utc_time(self.after)

    def payload(self):
        return {"schema_version": 1, "rule": dict(self.rule), "after": self.after}

    @classmethod
    def from_payload(cls, value):
        if (
            not isinstance(value, Mapping)
            or set(value) != {"schema_version", "rule", "after"}
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            raise ValueError("Invalid schedule request.")
        return cls(value["rule"], value["after"])


def next_result(value, request):
    if (
        not isinstance(value, Mapping)
        or set(value) != {"schema_version", "next_at"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        raise ValueError("Invalid schedule result.")
    next_at = value["next_at"]
    if next_at != "" and utc_time(next_at) <= utc_time(request.after):
        raise ValueError("A schedule result must be strictly in the future.")
    return next_at or None
