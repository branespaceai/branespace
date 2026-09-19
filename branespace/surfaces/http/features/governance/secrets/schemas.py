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
        return cls(
            schema_version=projection.schema_version,
            connection_type_id=projection.connection_type_id,
            requirement_name=projection.requirement_name,
            configured=projection.configured,
        )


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
        return cls(
            schema_version=projection.schema_version,
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            connection_type_id=projection.connection_type_id,
            requirement_name=projection.requirement_name,
            configured=projection.configured,
            operation=projection.operation,
            managed_profile_reconciliation=(projection.managed_profile_reconciliation),
        )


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
        return cls(
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            secret_ref=projection.secret_ref,
            namespace=projection.namespace,
            event_type=projection.event_type,
        )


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
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            event_type=projection.event_type,
            secret_event_types=projection.secret_event_types,
            default_set=projection.default_set,
            already_disabled=projection.already_disabled,
            already_deleted=projection.already_deleted,
            connection=(
                ConnectionRecordResponse.from_projection(projection.connection)
                if projection.connection is not None
                else None
            ),
        )
