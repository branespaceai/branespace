from __future__ import annotations

from dataclasses import dataclass

LOCAL_CLI_COMMAND_ORIGIN = "local.cli"
LOCAL_HTTP_COMMAND_ORIGIN = "local.http"
INTERNAL_RELEVANCE_QUERY_COMMAND_ORIGIN = "internal.relevance.query"
INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN = (
    "internal.relevance.projection_maintenance"
)


class CommandValidationError(ValueError):
    """Raised when command policy input violates domain invariants."""


@dataclass(frozen=True)
class CommandDescriptor:
    name: str
    allowed_origins: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", require_non_empty("command_name", self.name))
        origins = tuple(
            require_non_empty("allowed_origin", origin) for origin in self.allowed_origins
        )
        if not origins:
            raise CommandValidationError("allowed_origins must not be empty.")
        if len(origins) != len(set(origins)):
            raise CommandValidationError("allowed_origins must not contain duplicates.")
        object.__setattr__(self, "allowed_origins", tuple(sorted(origins)))


@dataclass(frozen=True)
class CommandRequest:
    command_name: str
    origin: str | None
    actor_id: str | None = None
    caller_plugin_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(self, "origin", require_non_empty("origin", self.origin))
        if self.actor_id is not None:
            object.__setattr__(self, "actor_id", require_non_empty("actor_id", self.actor_id))
        if self.caller_plugin_id is not None:
            object.__setattr__(
                self,
                "caller_plugin_id",
                require_non_empty("caller_plugin_id", self.caller_plugin_id),
            )


@dataclass(frozen=True)
class CommandDecision:
    command_name: str
    origin: str
    allowed: bool
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(self, "origin", require_non_empty("origin", self.origin))
        if not isinstance(self.allowed, bool):
            raise CommandValidationError("allowed must be a bool.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise CommandValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CommandValidationError(f"{field_name} must not be empty or padded.")
    return value
