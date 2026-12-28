from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from branespace.surfaces.http.features.governance.connections.schemas import (
    ConnectionRecordResponse,
)
from branespace.surfaces.http.features.governance.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    DefaultConnectionCredentialCommandProjection,
    DefaultConnectionCredentialStatusProjection,
    SecretCommandProjection,
)
from branespace.surfaces.http.transport.response_projection import projection_fields


class SecretStoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret_ref: str
    secret_value: str


class SecretUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret_ref: str
    secret_value: str


class SecretDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secret_ref: str


class ConnectionOnboardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_type_id: str
    display_name: str
    settings: dict[str, Any]
    secret_values: dict[str, str]
    explicit_secret_refs: dict[str, str]
    set_default: bool = False


class DefaultConnectionCredentialConfigureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_type_id: str
    requirement_name: str
    secret_value: str


class DefaultConnectionCredentialStatusResponse(BaseModel):
    schema_version: int
    connection_type_id: str
    requirement_name: str
    configured: bool

    @classmethod
    def from_projection(
        cls,
        projection: DefaultConnectionCredentialStatusProjection,
    ) -> DefaultConnectionCredentialStatusResponse:
        return cls(**projection_fields(projection, DefaultConnectionCredentialStatusResponse))


class DefaultConnectionCredentialCommandResponse(BaseModel):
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
    managed_profile_reconciliation: (
        Literal[
            "completed",
            "not_applicable",
            "required",
        ]
        | None
    )

    @classmethod
    def from_projection(
        cls,
        projection: DefaultConnectionCredentialCommandProjection,
    ) -> DefaultConnectionCredentialCommandResponse:
        return cls(**projection_fields(projection, DefaultConnectionCredentialCommandResponse))


class SecretCommandResponse(BaseModel):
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

    @classmethod
    def from_projection(
        cls,
        projection: SecretCommandProjection,
    ) -> SecretCommandResponse:
        return cls(**projection_fields(projection, SecretCommandResponse))


class ConnectionOnboardingCommandResponse(BaseModel):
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
    connection: ConnectionRecordResponse | None

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionOnboardingCommandProjection,
    ) -> ConnectionOnboardingCommandResponse:
        return cls(
            **projection_fields(
                projection, ConnectionOnboardingCommandResponse, exclude=("connection",)
            ),
            connection=(
                ConnectionRecordResponse.from_projection(projection.connection)
                if projection.connection is not None
                else None
            ),
        )
