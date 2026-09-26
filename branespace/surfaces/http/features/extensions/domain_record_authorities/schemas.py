from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import (
    DomainRecordAuthorityListProjection,
    DomainRecordAuthorityProjection,
)


class DomainRecordAuthorityExternalSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_settings_revision: str | None = Field(default=None, max_length=255)
    mode_id: str = Field(min_length=1, max_length=255)
    authorize_exact_scope: Literal[True]


class DomainRecordAuthorityLocalSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_settings_revision: str | None = Field(default=None, max_length=255)


class DomainRecordAuthorityModeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode_id: str
    kind: Literal["core_local", "plugin_local_provider", "external_provider"]
    selected: bool
    ready: bool
    blocker_codes: list[str]


class DomainRecordAuthorityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    plugin_id: str
    plugin_version: str
    manifest_digest: str
    settings_revision: str | None
    selected_mode_id: str
    record_type_ids: list[str]
    disclosure_codes: list[str]
    modes: list[DomainRecordAuthorityModeResponse]
    authority_scope_digest: str | None = None

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordAuthorityProjection,
    ) -> DomainRecordAuthorityResponse:
        return cls(
            plugin_id=projection.plugin_id,
            plugin_version=projection.plugin_version,
            manifest_digest=projection.manifest_digest,
            settings_revision=projection.settings_revision,
            authority_scope_digest=projection.authority_scope_digest,
            selected_mode_id=projection.selected_mode_id,
            record_type_ids=list(projection.record_type_ids),
            disclosure_codes=list(projection.disclosure_codes),
            modes=[
                DomainRecordAuthorityModeResponse(
                    mode_id=mode.mode_id,
                    kind=mode.kind,
                    selected=mode.selected,
                    ready=mode.ready,
                    blocker_codes=list(mode.blocker_codes),
                )
                for mode in projection.modes
            ],
        )


class DomainRecordAuthorityListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    authorities: list[DomainRecordAuthorityResponse]

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordAuthorityListProjection,
    ) -> DomainRecordAuthorityListResponse:
        return cls(
            authorities=[
                DomainRecordAuthorityResponse.from_projection(authority)
                for authority in projection.authorities
            ]
        )


__all__ = tuple(name for name in globals() if name.startswith("DomainRecordAuthority"))
