from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True)
class ConnectionRecordResult:
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: str
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None
    deleted_at: str | None


@dataclass(frozen=True)
class ConnectionCommandResult(ConnectionRecordResult):
    event_type: str | None
    already_disabled: bool
    already_deleted: bool


@dataclass(frozen=True)
class ConnectionOnboardingResult(ConnectionCommandResult):
    secret_event_types: tuple[str, ...]
    default_set: bool


@dataclass(frozen=True)
class ConnectionListResult:
    app_home: Path
    connections: tuple[ConnectionRecordResult, ...]


@dataclass(frozen=True)
class ConnectionInspectResult:
    app_home: Path
    connection: ConnectionRecordResult


@dataclass(frozen=True)
class ConnectionDefaultResult:
    connection_type_id: str
    connection_id: str
    set_at: str


@dataclass(frozen=True, slots=True, repr=False)
class ConnectionDefinitionReview:
    """Navigation to an active saved connection whose plugin definition changed."""

    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    display_name: str


@dataclass(frozen=True)
class ConnectionDefaultResolutionResult:
    app_home: Path
    connection_type_id: str
    default_connection_id: str | None
    available: bool
    reason: str | None
    connection: ConnectionRecordResult | None
    definition_review: ConnectionDefinitionReview | None = None


@dataclass(frozen=True)
class DefaultConnectionCredentialStatusResult:
    connection_type_id: str
    requirement_name: str
    configured: bool


@dataclass(frozen=True)
class DefaultConnectionCredentialConfigureResult(DefaultConnectionCredentialStatusResult):
    operation: Literal["created", "rotated"]
