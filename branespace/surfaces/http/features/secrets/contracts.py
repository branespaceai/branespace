from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.surfaces.http.features.connections.contracts import ConnectionRecordProjection


class SecretCommandRejected(ValueError):
    """Raised when a secret or onboarding command is rejected before mutation."""


@dataclass(frozen=True)
class SecretCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    secret_ref: str | None
    namespace: str | None
    event_type: str | None


@dataclass(frozen=True)
class ConnectionOnboardingCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    event_type: str | None
    secret_event_types: tuple[str, ...]
    default_set: bool | None
    already_disabled: bool | None
    already_deleted: bool | None
    connection: ConnectionRecordProjection | None


class SecretCommand(Protocol):
    def store(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
        secret_value: str,
    ) -> SecretCommandProjection: ...

    def update(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
        secret_value: str,
    ) -> SecretCommandProjection: ...

    def delete(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        secret_ref: str,
    ) -> SecretCommandProjection: ...

    def onboard_connection(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        display_name: str,
        settings: Mapping[str, Any],
        secret_values: Mapping[str, str],
        explicit_secret_refs: Mapping[str, str],
        set_default: bool,
    ) -> ConnectionOnboardingCommandProjection: ...
