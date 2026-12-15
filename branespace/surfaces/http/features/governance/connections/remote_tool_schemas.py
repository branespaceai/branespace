"""Closed remote-client selectors and public choice metadata."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

OpaqueId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
ConnectionId = Annotated[str, Field(pattern=r"^conn_[0-9a-f]{32}$")]
SourceId = Annotated[
    str, Field(min_length=1, max_length=255, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
]


class RemoteClientQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    connection_id: ConnectionId


class RemoteClientClearRequest(RemoteClientQuery):
    expected_revision: int = Field(ge=0, lt=2**63 - 1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class RemoteClientSaveRequest(RemoteClientClearRequest):
    remote_client_options_snapshot_id: OpaqueId
    option_id: OpaqueId


class RemoteClientOptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    option_id: OpaqueId
    client_id: str = Field(min_length=1, max_length=255)
    public_name: str = Field(min_length=1, max_length=128)
    provider_plugin_id: str = Field(min_length=1, max_length=255)


class RemoteClientOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_id: Literal["agent.tool.remote_client_options.v1"]
    remote_client_options_snapshot_id: OpaqueId
    source_id: SourceId
    connection_id: ConnectionId
    source_public_name: str = Field(min_length=1, max_length=128)
    authentication_class: Literal["none", "static_bearer", "oauth_bearer"]
    options: list[RemoteClientOptionResponse] = Field(max_length=256)
    selection_revision: int = Field(ge=0, lt=2**63)
    expires_in_seconds: int = Field(ge=0, le=60)
    renewal: RemoteCatalogGrantResponse | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class RemoteClientChoiceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: SourceId
    connection_id: ConnectionId
    selection_id: OpaqueId | None
    revision: int = Field(ge=0, lt=2**63)
    state: Literal["unselected", "selected", "cleared"]
    client_id: str | None = Field(max_length=255)
    provider_plugin_id: str | None = Field(max_length=255)


class RemoteClientChoiceMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    selection: RemoteClientChoiceResponse
    duplicate: bool


class RemoteCatalogGrantRequest(RemoteClientQuery):
    authority_requirement_id: OpaqueId
    expected_selection_revision: int = Field(ge=1, lt=2**63)
    expected_grant_revision: int | None = Field(ge=1, lt=2**63)
    idempotency_key: str = Field(min_length=1, max_length=128)


class RemoteCatalogAuthorizeRequest(RemoteCatalogGrantRequest):
    presenter_proof: dict[str, object] | None = Field(default=None, max_length=16)


class StaticMcpRecipientReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_id: Literal["agent.tool.static_mcp_recipient_review.v1"]
    schema_version: Literal[1]
    authority_requirement_id: OpaqueId
    acceptance_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    canonical_request_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    trusted_rendering_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    fingerprint: str = Field(pattern=r"^[0-9a-f]{16}$")
    issued_at: str = Field(max_length=20)
    expires_at: str = Field(max_length=20)
    rendering: str = Field(min_length=1, max_length=16_384)


class RemoteCatalogGrantResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    authority_requirement_id: OpaqueId
    source_id: SourceId
    connection_id: ConnectionId
    client_id: str = Field(min_length=1, max_length=255)
    endpoint: str = Field(min_length=1, max_length=2048)
    authentication_class: Literal["none", "static_bearer", "oauth_bearer"]
    recipient_review: StaticMcpRecipientReviewResponse | None = None
    selection_revision: int = Field(ge=1, lt=2**63)
    grant_revision: int | None = Field(ge=1, lt=2**63)
    grant_status: Literal["missing", "active", "revoked"]
    caller_plugin_id: Literal["ai.branespace.core.remote_tool_catalog_caller"]
    capability_name: Literal["mcp.catalog.read"]
    risk_class: Literal["high", "critical"]
    authority_scope_schema_id: Literal["mcp.catalog.read.authority_scope.v1"]
    authority_scope_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_id: str = Field(min_length=1, max_length=255)
    provider_plugin_id: str = Field(min_length=1, max_length=255)
    network_policy_class: str = Field(min_length=1, max_length=128)
    data_egress_class: str = Field(min_length=1, max_length=128)
    expires_in_seconds: int = Field(ge=0, le=60)


class RemoteCatalogGrantMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    authority_requirement_id: OpaqueId
    source_id: SourceId
    connection_id: ConnectionId
    action: Literal["authorize", "revoke"]
    duplicate: bool


class RemoteCatalogDiscoverRequest(RemoteCatalogGrantRequest):
    expected_grant_revision: int = Field(ge=1, lt=2**63)


class RemoteCatalogOperationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation_id: OpaqueId
    source_id: SourceId
    connection_id: ConnectionId
    status: Literal["reserved", "dispatch_started", "observed", "rejected", "unavailable"]
    dispatch_status: Literal["started", "not_started", "unknown"]
    diagnostic_code: (
        Literal[
            "provider_unavailable",
            "catalog_invalid",
            "catalog_limit_exceeded",
            "endpoint_rejected",
            "authorization_required",
            "credential_reflection_blocked",
        ]
        | None
    )
    expires_at_epoch_ms: int | None = Field(ge=1, lt=2**63)
    duplicate: bool
    catalog_available: bool
    accepted_count: int | None = Field(default=None, ge=0, le=128)
    rejected_count: int | None = Field(default=None, ge=0, le=128)


class RemoteCatalogLatestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: SourceId
    connection_id: ConnectionId
    operation: RemoteCatalogOperationResponse | None


class RemoteSourceReadQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RemoteSourceListQuery(RemoteSourceReadQuery):
    limit: int = Field(default=50, ge=1, le=100)
    after_source_id: SourceId | None = None

    @field_validator("limit", mode="before")
    @classmethod
    def decimal_limit(cls, value):
        if type(value) is str:
            if re.fullmatch(r"[1-9][0-9]{0,2}", value) is None:
                raise ValueError("Invalid source limit.")
            return int(value)
        return value


class RemoteSourceCreateRequest(RemoteClientQuery):
    public_name: str = Field(min_length=1, max_length=128)
    endpoint_setting_field: str = Field(min_length=1, max_length=128)
    authentication_class: Literal["none", "static_bearer", "oauth_bearer"]
    idempotency_key: str = Field(min_length=1, max_length=128)


class RemoteSourceUpdateRequest(RemoteSourceCreateRequest):
    expected_revision: int = Field(ge=1, lt=2**63)


class RemoteSourceTransitionRequest(RemoteSourceReadQuery):
    expected_revision: int = Field(ge=1, lt=2**63)
    idempotency_key: str = Field(min_length=1, max_length=128)


class RemoteSourceResponse(RemoteSourceReadQuery):
    source_id: SourceId
    origin_class: Literal["plugin_facet", "custom_brane"]
    public_name: str = Field(min_length=1, max_length=128)
    state: Literal["declared", "active", "disabled", "deleted"]
    revision: int | None = Field(ge=1, lt=2**63)
    connection_type_id: str = Field(min_length=1, max_length=255)
    endpoint_setting_field: str = Field(min_length=1, max_length=128)
    authentication_class: Literal["none", "static_bearer", "oauth_bearer"]
    connection_id: ConnectionId | None
    owner_plugin_id: str | None = Field(min_length=1, max_length=255)


class RemoteSourceListResponse(RemoteSourceReadQuery):
    sources: list[RemoteSourceResponse] = Field(max_length=100)
    limit: int = Field(ge=1, le=100)
    returned_count: int = Field(ge=0, le=100)
    next_after_source_id: SourceId | None


class RemoteSourceMutationResponse(RemoteSourceReadQuery):
    source: RemoteSourceResponse
    duplicate: bool
