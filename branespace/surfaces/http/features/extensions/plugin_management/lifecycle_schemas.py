from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginActivationCommandProjection,
    PluginInstallCommandProjection,
    PluginLifecycleChangeProjection,
    PluginRecordPreparationProjection,
)

RuntimeReconciliation = Literal[
    "not_required",
    "managed_reconnect",
    "manual_development_restart",
]


class PluginLifecycleIdentityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_source_version: str | None = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    expected_source_manifest_digest: str | None = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    expected_lifecycle_version: str | None = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    expected_lifecycle_state: Literal["installed", "enabled", "disabled"] | None


class PluginInstallCommandResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    already_installed: bool
    release_replaced: bool
    runtime_loaded: Literal[False] = False
    runtime_reconciliation: RuntimeReconciliation

    @classmethod
    def from_projection(
        cls,
        projection: PluginInstallCommandProjection,
        *,
        runtime_reconciliation: RuntimeReconciliation,
    ) -> PluginInstallCommandResponse:
        return cls(
            plugin_id=projection.plugin_id,
            name=projection.name,
            version=projection.version,
            state=projection.state,
            enabled=projection.enabled,
            already_installed=projection.already_installed,
            release_replaced=projection.release_replaced,
            runtime_reconciliation=runtime_reconciliation,
        )


class PluginLifecycleChangeResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    state: str | None
    enabled: bool
    changed: bool
    runtime_reconciliation: RuntimeReconciliation
    managed_skill_manifest_digest: str | None = Field(default=None, exclude_if=lambda v: v is None)

    @classmethod
    def from_projection(
        cls,
        projection: PluginLifecycleChangeProjection,
        *,
        runtime_reconciliation: RuntimeReconciliation,
    ) -> PluginLifecycleChangeResponse:
        return cls(
            plugin_id=projection.plugin_id,
            name=projection.name,
            version=projection.version,
            state=projection.state,
            enabled=projection.enabled,
            changed=projection.changed,
            managed_skill_manifest_digest=projection.managed_skill_manifest_digest,
            runtime_reconciliation=runtime_reconciliation,
        )


class PluginActivationCommandResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    activated: bool
    already_activated: bool
    event_appended: bool
    manifest_path: str | None
    manifest_digest: str | None
    runtime_artifact_revision: str | None
    failure_code: str | None
    failure_detail: str | None
    runtime_reconciliation: RuntimeReconciliation
    managed_skill_manifest_digest: str | None = Field(default=None, exclude_if=lambda v: v is None)

    @classmethod
    def from_projection(
        cls,
        projection: PluginActivationCommandProjection,
        *,
        runtime_reconciliation: RuntimeReconciliation,
    ) -> PluginActivationCommandResponse:
        return cls(
            plugin_id=projection.plugin_id,
            name=projection.name,
            version=projection.version,
            activated=projection.activated,
            already_activated=projection.already_activated,
            event_appended=projection.event_appended,
            manifest_path=projection.manifest_path,
            manifest_digest=projection.manifest_digest,
            runtime_artifact_revision=projection.runtime_artifact_revision,
            failure_code=projection.failure_code,
            failure_detail=projection.failure_detail,
            managed_skill_manifest_digest=projection.managed_skill_manifest_digest,
            runtime_reconciliation=runtime_reconciliation,
        )


class PluginRecordPreparationResponse(BaseModel):
    request_id: str
    monitor_token: str = Field(repr=False)
    plugin_id: str
    name: str
    version: str
    manifest_digest: str
    runtime_artifact_revision: str | None
    preparation_accepted: Literal[True] = True
    runtime_reconciliation: Literal["managed_reconnect"] = "managed_reconnect"

    @classmethod
    def from_projection(cls, projection: PluginRecordPreparationProjection):
        return cls(
            request_id=projection.request_id,
            monitor_token=projection.monitor_token,
            plugin_id=projection.plugin_id,
            name=projection.name,
            version=projection.version,
            manifest_digest=projection.manifest_digest,
            runtime_artifact_revision=projection.runtime_artifact_revision,
        )
