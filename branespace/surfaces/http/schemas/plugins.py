from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.plugins import (
    PluginListEntryProjection,
    PluginListProjection,
    PluginPreflightBlockerProjection,
    PluginPreflightEntryProjection,
    PluginPreflightProjection,
    PluginSourceConflictProjection,
    PluginSourceErrorProjection,
)


class PluginSourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: PluginSourceErrorProjection,
    ) -> PluginSourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class PluginSourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: PluginSourceConflictProjection,
    ) -> PluginSourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class PluginListEntryResponse(BaseModel):
    plugin_id: str
    name: str
    version: str
    source_discovered: bool
    manifest_path: str | None
    installed: bool | None
    lifecycle_state: str | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool

    @classmethod
    def from_projection(
        cls,
        entry: PluginListEntryProjection,
    ) -> PluginListEntryResponse:
        return cls(
            plugin_id=entry.plugin_id,
            name=entry.name,
            version=entry.version,
            source_discovered=entry.source_discovered,
            manifest_path=entry.manifest_path,
            installed=entry.installed,
            lifecycle_state=entry.lifecycle_state,
            enabled=entry.enabled,
            activated=entry.activated,
            runtime_loaded=entry.runtime_loaded,
        )


class PluginListResponse(BaseModel):
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResponse, ...]
    source_conflicts: tuple[PluginSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    entries: tuple[PluginListEntryResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginListProjection,
    ) -> PluginListResponse:
        return cls(
            app_home=projection.app_home,
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            activation_error=projection.activation_error,
            entries=tuple(
                PluginListEntryResponse.from_projection(entry) for entry in projection.entries
            ),
        )


class PluginPreflightBlockerResponse(BaseModel):
    code: str
    detail: str

    @classmethod
    def from_projection(
        cls,
        blocker: PluginPreflightBlockerProjection,
    ) -> PluginPreflightBlockerResponse:
        return cls(code=blocker.code, detail=blocker.detail)


class PluginPreflightEntryResponse(BaseModel):
    plugin_id: str
    name: str
    lifecycle_state: str
    lifecycle_version: str
    preflight_state: str
    manifest_version: str | None
    manifest_path: str | None
    blockers: tuple[PluginPreflightBlockerResponse, ...]

    @classmethod
    def from_projection(
        cls,
        entry: PluginPreflightEntryProjection,
    ) -> PluginPreflightEntryResponse:
        return cls(
            plugin_id=entry.plugin_id,
            name=entry.name,
            lifecycle_state=entry.lifecycle_state,
            lifecycle_version=entry.lifecycle_version,
            preflight_state=entry.preflight_state,
            manifest_version=entry.manifest_version,
            manifest_path=entry.manifest_path,
            blockers=tuple(
                PluginPreflightBlockerResponse.from_projection(blocker)
                for blocker in entry.blockers
            ),
        )


class PluginPreflightResponse(BaseModel):
    app_home: str
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResponse, ...]
    source_conflicts: tuple[PluginSourceConflictResponse, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    eligible_count: int
    blocked_count: int
    skipped_count: int
    entries: tuple[PluginPreflightEntryResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginPreflightProjection,
    ) -> PluginPreflightResponse:
        return cls(
            app_home=projection.app_home,
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                PluginSourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                PluginSourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            lifecycle_record_count=projection.lifecycle_record_count,
            lifecycle_error=projection.lifecycle_error,
            eligible_count=projection.eligible_count,
            blocked_count=projection.blocked_count,
            skipped_count=projection.skipped_count,
            entries=tuple(
                PluginPreflightEntryResponse.from_projection(entry) for entry in projection.entries
            ),
        )
