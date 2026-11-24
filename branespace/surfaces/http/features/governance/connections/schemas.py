from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionCommandProjection,
    ConnectionDefaultCommandProjection,
    ConnectionDefaultProjection,
    ConnectionListProjection,
    ConnectionRecordProjection,
)


class ConnectionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_type_id: str
    display_name: str
    settings: dict[str, Any]
    secret_refs: dict[str, str]


class ConnectionDefinitionReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    saved_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    current_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    updated_at: str = Field(min_length=1, max_length=40)


class ConnectionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str
    settings: dict[str, Any]
    secret_refs: dict[str, str]
    definition_review: ConnectionDefinitionReviewRequest | None = None


class ConnectionDefaultSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_type_id: str
    connection_id: str


class ConnectionRecordResponse(BaseModel):
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: str
    settings: dict[str, Any]
    secret_refs: dict[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None
    deleted_at: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionRecordProjection,
    ) -> ConnectionRecordResponse:
        return cls(
            connection_id=projection.connection_id,
            display_name=projection.display_name,
            connection_type_id=projection.connection_type_id,
            declaring_plugin_id=projection.declaring_plugin_id,
            connection_type_digest=projection.connection_type_digest,
            status=projection.status,
            settings=json_object(projection.settings),
            secret_refs=dict(projection.secret_refs),
            created_at=projection.created_at,
            updated_at=projection.updated_at,
            disabled_at=projection.disabled_at,
            deleted_at=projection.deleted_at,
        )


class ConnectionDefaultResponse(BaseModel):
    connection_type_id: str
    connection_id: str | None
    available: bool
    reason: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionDefaultProjection,
    ) -> ConnectionDefaultResponse:
        return cls(
            connection_type_id=projection.connection_type_id,
            connection_id=projection.connection_id,
            available=projection.available,
            reason=projection.reason,
        )


class ConnectionListResponse(BaseModel):
    schema_version: Literal[1]
    returned_count: int
    default_count: int
    connections: list[ConnectionRecordResponse]
    defaults: list[ConnectionDefaultResponse]

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionListProjection,
    ) -> ConnectionListResponse:
        return cls(
            schema_version=projection.schema_version,
            returned_count=projection.returned_count,
            default_count=projection.default_count,
            connections=[
                ConnectionRecordResponse.from_projection(connection)
                for connection in projection.connections
            ],
            defaults=[
                ConnectionDefaultResponse.from_projection(default)
                for default in projection.defaults
            ],
        )


class ConnectionCommandResponse(BaseModel):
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
    already_disabled: bool | None
    already_deleted: bool | None
    connection: ConnectionRecordResponse | None

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionCommandProjection,
    ) -> ConnectionCommandResponse:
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
            already_disabled=projection.already_disabled,
            already_deleted=projection.already_deleted,
            connection=(
                ConnectionRecordResponse.from_projection(projection.connection)
                if projection.connection is not None
                else None
            ),
        )


class ConnectionDefaultCommandResponse(BaseModel):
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
    connection_id: str | None
    set_at: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ConnectionDefaultCommandProjection,
    ) -> ConnectionDefaultCommandResponse:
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
            connection_type_id=projection.connection_type_id,
            connection_id=projection.connection_id,
            set_at=projection.set_at,
        )


def json_object(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, dict):
        raise ValueError("connection settings must be a JSON object.")
    return compatible
