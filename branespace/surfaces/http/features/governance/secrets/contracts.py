from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionRecordProjection,
)

DEFAULT_CONNECTION_CREDENTIAL_SCHEMA_VERSION = 1
DEFAULT_CONNECTION_CREDENTIAL_COMMAND_SCHEMA_VERSION = 2
type ManagedProfileReconciliationState = Literal[
    "completed",
    "not_applicable",
    "required",
]


class SecretCommandRejected(ValueError):
    """Raised when a secret or onboarding command is rejected before mutation."""


class SecretCommandUnavailable(RuntimeError):
    """Raised when secret infrastructure cannot provide a definite result."""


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


@dataclass(frozen=True)
class DefaultConnectionCredentialStatusProjection:
    schema_version: int
    connection_type_id: str
    requirement_name: str
    configured: bool


@dataclass(frozen=True)
class DefaultConnectionCredentialCommandProjection:
    schema_version: int
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection_type_id: str | None
    requirement_name: str | None
    configured: bool | None
    operation: Literal["created", "rotated"] | None
    managed_profile_reconciliation: ManagedProfileReconciliationState | None


class SecretCommand(Protocol):
    def inspect_default_connection_credential(
        self,
        *,
        connection_type_id: str,
        requirement_name: str,
    ) -> DefaultConnectionCredentialStatusProjection: ...

    def configure_default_connection_credential(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        requirement_name: str,
        secret_value: str,
    ) -> DefaultConnectionCredentialCommandProjection: ...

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
