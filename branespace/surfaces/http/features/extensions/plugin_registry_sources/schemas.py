from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import (
    PluginRegistryCatalogItemProjection,
    PluginRegistryCatalogProjection,
    PluginRegistryProbeProjection,
    PluginRegistryRecommendedSourceProjection,
    PluginRegistrySourceListProjection,
    PluginRegistrySourceMutationProjection,
    PluginRegistrySourceProjection,
    PluginRegistryTrustedKeyProjection,
)

SOURCE_ID_PATTERN = r"^registry_source_[0-9a-f]{32}$"
REVISION_PATTERN = r"^rev_[0-9a-f]{32}$"
SHA256_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"
REGISTRY_ID_PATTERN = r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$"
KEY_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
TIMESTAMP_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
MAX_ACQUISITION_REASON_LENGTH = 256


class PluginRegistryProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    base_url: str = Field(min_length=1, max_length=2_048)
    allow_insecure_http: bool


class PluginRegistrySourceCreateRequest(PluginRegistryProbeRequest):
    kind: Literal["official", "custom"]
    display_name: str = Field(min_length=1, max_length=128)
    enabled: bool
    priority: int = Field(ge=0, le=1_000)
    expected_registry_id: str = Field(pattern=REGISTRY_ID_PATTERN, max_length=255)
    expected_identity_digest: str = Field(pattern=SHA256_DIGEST_PATTERN)


class PluginRegistrySourceReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=REVISION_PATTERN)
    display_name: str = Field(min_length=1, max_length=128)
    enabled: bool
    priority: int = Field(ge=0, le=1_000)


class PluginRegistrySourceDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=REVISION_PATTERN)


class PluginAcquisitionTrustRequest(PluginRegistrySourceDeleteRequest):
    expected_root_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PluginAcquisitionInstallRequest(PluginRegistrySourceDeleteRequest):
    plugin_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
    version: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


class PluginAcquisitionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    source_revision: str = Field(pattern=REVISION_PATTERN)
    registry_id: str | None = None
    root_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    requires_explicit_confirmation: bool | None = None
    changed: bool | None = None
    plugin_id: str | None = None
    version: str | None = None
    package_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    state: Literal["installed", "enabled", "disabled"] | None = None
    acquired: bool | None = None
    activation_changed: Literal[False] | None = None


class PluginRegistryTrustedKeyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_id: str = Field(min_length=1, max_length=128, pattern=KEY_ID_PATTERN)
    algorithm: Literal["ed25519"]
    fingerprint: str = Field(pattern=SHA256_DIGEST_PATTERN)
    status: Literal["active", "retired", "prototype-placeholder"]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryTrustedKeyProjection,
    ) -> PluginRegistryTrustedKeyResponse:
        return cls.model_validate(projection, from_attributes=True)


class PluginRegistryRecommendedSourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["official", "custom"]
    display_name: str
    base_url: str
    allow_insecure_http: bool

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryRecommendedSourceProjection,
    ) -> PluginRegistryRecommendedSourceResponse:
        return cls.model_validate(projection, from_attributes=True)


class PluginRegistrySourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    kind: Literal["official", "custom"]
    registry_id: str = Field(pattern=REGISTRY_ID_PATTERN, max_length=255)
    display_name: str
    base_url: str
    api_base_url: str
    protocol_version: Literal["1.0"]
    anonymous_access: bool
    enabled: bool
    priority: int = Field(ge=0, le=1_000)
    allow_insecure_http: bool
    identity_digest: str = Field(pattern=SHA256_DIGEST_PATTERN)
    revision: str = Field(pattern=REVISION_PATTERN)
    status: Literal["active", "deleted"]
    created_at: str = Field(pattern=TIMESTAMP_PATTERN)
    updated_at: str = Field(pattern=TIMESTAMP_PATTERN)
    deleted_at: str | None = Field(pattern=TIMESTAMP_PATTERN)
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str = Field(
        min_length=1,
        max_length=MAX_ACQUISITION_REASON_LENGTH,
    )
    trusted_keys: list[PluginRegistryTrustedKeyResponse]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistrySourceProjection,
    ) -> PluginRegistrySourceResponse:
        return cls(
            source_id=projection.source_id,
            kind=projection.kind,
            registry_id=projection.registry_id,
            display_name=projection.display_name,
            base_url=projection.base_url,
            api_base_url=projection.api_base_url,
            protocol_version=projection.protocol_version,
            anonymous_access=projection.anonymous_access,
            enabled=projection.enabled,
            priority=projection.priority,
            allow_insecure_http=projection.allow_insecure_http,
            identity_digest=projection.identity_digest,
            revision=projection.revision,
            status=projection.status,
            created_at=projection.created_at,
            updated_at=projection.updated_at,
            deleted_at=projection.deleted_at,
            acquisition_ready=projection.acquisition_ready,
            acquisition_available=projection.acquisition_available,
            acquisition_unavailable_reason=projection.acquisition_unavailable_reason,
            trusted_keys=[
                PluginRegistryTrustedKeyResponse.from_projection(key)
                for key in projection.trusted_keys
            ],
        )


class PluginRegistrySourceListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    recommended: PluginRegistryRecommendedSourceResponse
    acquisition_available: bool
    acquisition_unavailable_reason: str = Field(
        min_length=1,
        max_length=MAX_ACQUISITION_REASON_LENGTH,
    )
    sources: list[PluginRegistrySourceResponse]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistrySourceListProjection,
    ) -> PluginRegistrySourceListResponse:
        return cls(
            recommended=PluginRegistryRecommendedSourceResponse.from_projection(
                projection.recommended
            ),
            acquisition_available=projection.acquisition_available,
            acquisition_unavailable_reason=projection.acquisition_unavailable_reason,
            sources=[
                PluginRegistrySourceResponse.from_projection(source)
                for source in projection.sources
            ],
        )


class PluginRegistryProbeProjectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registry_id: str = Field(pattern=REGISTRY_ID_PATTERN, max_length=255)
    registry_name: str
    base_url: str
    api_base_url: str
    protocol_version: Literal["1.0"]
    anonymous_access: bool
    identity_digest: str = Field(pattern=SHA256_DIGEST_PATTERN)
    acquisition_ready: bool
    acquisition_available: bool
    acquisition_unavailable_reason: str = Field(
        min_length=1,
        max_length=MAX_ACQUISITION_REASON_LENGTH,
    )
    trusted_keys: list[PluginRegistryTrustedKeyResponse]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryProbeProjection,
    ) -> PluginRegistryProbeProjectionResponse:
        return cls(
            registry_id=projection.registry_id,
            registry_name=projection.registry_name,
            base_url=projection.base_url,
            api_base_url=projection.api_base_url,
            protocol_version=projection.protocol_version,
            anonymous_access=projection.anonymous_access,
            identity_digest=projection.identity_digest,
            acquisition_ready=projection.acquisition_ready,
            acquisition_available=projection.acquisition_available,
            acquisition_unavailable_reason=projection.acquisition_unavailable_reason,
            trusted_keys=[
                PluginRegistryTrustedKeyResponse.from_projection(key)
                for key in projection.trusted_keys
            ],
        )


class PluginRegistryProbeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    probe: PluginRegistryProbeProjectionResponse

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryProbeProjection,
    ) -> PluginRegistryProbeResponse:
        return cls(probe=PluginRegistryProbeProjectionResponse.from_projection(projection))


class PluginRegistrySourceMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: PluginRegistrySourceResponse
    changed: bool

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistrySourceMutationProjection,
    ) -> PluginRegistrySourceMutationResponse:
        return cls(
            source=PluginRegistrySourceResponse.from_projection(projection.source),
            changed=projection.changed,
        )


class PluginRegistrySourceGetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    source: PluginRegistrySourceResponse

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistrySourceProjection,
    ) -> PluginRegistrySourceGetResponse:
        return cls(source=PluginRegistrySourceResponse.from_projection(projection))


class PluginRegistryCatalogItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plugin_id: str
    display_name: str
    summary: str
    current_version: str
    release_channel: Literal["stable", "beta", "alpha"]
    publisher_id: str
    publisher_name: str
    publisher_verification: Literal["official", "verified", "community", "unverified"]
    trust_mode: Literal["trusted-native", "sandbox-only", "backend-only"]
    verification: Literal["official", "verified", "community", "unverified"]
    categories: list[str]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryCatalogItemProjection,
    ) -> PluginRegistryCatalogItemResponse:
        return cls.model_validate(projection, from_attributes=True)


class PluginRegistryCatalogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    registry_id: str = Field(pattern=REGISTRY_ID_PATTERN, max_length=255)
    page: int = Field(ge=1, le=10_000)
    page_size: int = Field(ge=1, le=50)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=1)
    acquisition_available: bool
    items: list[PluginRegistryCatalogItemResponse]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRegistryCatalogProjection,
    ) -> PluginRegistryCatalogResponse:
        return cls(
            source_id=projection.source_id,
            registry_id=projection.registry_id,
            page=projection.page,
            page_size=projection.page_size,
            total=projection.total,
            total_pages=projection.total_pages,
            acquisition_available=projection.acquisition_available,
            items=[
                PluginRegistryCatalogItemResponse.from_projection(item) for item in projection.items
            ],
        )
