from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
    validate_plugin_lifecycle_state,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourceManifestConflict

SOURCE_MANIFEST_MISSING = "source_manifest_missing"
SOURCE_MANIFEST_CONFLICT = "source_manifest_conflict"
ACTIVATION_MANIFEST_INVALID = "activation_manifest_invalid"
MANIFEST_PATH_MISMATCH = "manifest_path_mismatch"
MANIFEST_VERSION_MISMATCH = "manifest_version_mismatch"
REQUIRED_CAPABILITY_UNAVAILABLE = "required_capability_unavailable"
ACTIVATION_MIGRATION_MISSING = "activation_migration_missing"
ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED = "activation_private_storage_unsupported"


@dataclass(frozen=True)
class ActivationManifestCandidate:
    plugin_id: str
    manifest_path: str
    manifest: PluginManifest | None = None
    validation_error: str | None = None
    missing_migration_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_lifecycle_identifier("plugin_id", self.plugin_id),
        )
        object.__setattr__(
            self,
            "manifest_path",
            validate_lifecycle_string("manifest_path", self.manifest_path),
        )
        if self.manifest is None and self.validation_error is None:
            raise ValueError("activation manifest candidate needs manifest or validation_error.")
        if self.manifest is not None and self.validation_error is not None:
            raise ValueError("activation manifest candidate cannot have manifest and error.")
        if self.manifest is not None and not isinstance(self.manifest, PluginManifest):
            raise ValueError("activation manifest candidate manifest must be a PluginManifest.")
        if self.validation_error is not None and self.missing_migration_paths:
            raise ValueError("invalid activation manifest candidate cannot have migration errors.")
        if self.validation_error is not None:
            object.__setattr__(
                self,
                "validation_error",
                validate_lifecycle_string("validation_error", self.validation_error),
            )
        object.__setattr__(
            self,
            "missing_migration_paths",
            tuple(
                validate_lifecycle_string("missing_migration_path", path)
                for path in self.missing_migration_paths
            ),
        )


@dataclass(frozen=True)
class PluginActivationBlocker:
    code: str
    detail: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", validate_lifecycle_string("code", self.code))
        object.__setattr__(self, "detail", validate_lifecycle_string("detail", self.detail))


@dataclass(frozen=True)
class PluginActivationPreflightRecord:
    plugin_id: str
    lifecycle_state: PluginLifecycleState
    eligible: bool
    blockers: tuple[PluginActivationBlocker, ...]
    lifecycle_version: str
    manifest_version: str | None
    manifest_path: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_lifecycle_identifier("plugin_id", self.plugin_id),
        )
        object.__setattr__(
            self,
            "lifecycle_state",
            validate_plugin_lifecycle_state(self.lifecycle_state),
        )
        object.__setattr__(
            self,
            "lifecycle_version",
            validate_lifecycle_string("lifecycle_version", self.lifecycle_version),
        )
        if self.manifest_version is not None:
            object.__setattr__(
                self,
                "manifest_version",
                validate_lifecycle_string("manifest_version", self.manifest_version),
            )
        if self.manifest_path is not None:
            object.__setattr__(
                self,
                "manifest_path",
                validate_lifecycle_string("manifest_path", self.manifest_path),
            )
        object.__setattr__(self, "blockers", tuple(self.blockers))

    @property
    def skipped(self) -> bool:
        return self.lifecycle_state is not PluginLifecycleState.ENABLED


@dataclass(frozen=True)
class PluginActivationPreflightReport:
    records: tuple[PluginActivationPreflightRecord, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "records", tuple(self.records))

    @property
    def eligible_count(self) -> int:
        return sum(1 for record in self.records if record.eligible)

    @property
    def blocked_count(self) -> int:
        return sum(
            1
            for record in self.records
            if record.lifecycle_state is PluginLifecycleState.ENABLED and record.blockers
        )

    @property
    def skipped_count(self) -> int:
        return sum(1 for record in self.records if record.skipped)


def build_activation_preflight_report(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    activation_candidates: Iterable[ActivationManifestCandidate],
    source_conflicts: Iterable[SourceManifestConflict],
) -> PluginActivationPreflightReport:
    lifecycle_records = tuple(lifecycle_records)
    candidates_by_id = {candidate.plugin_id: candidate for candidate in activation_candidates}
    conflicts_by_id = {conflict.canonical_id: conflict for conflict in source_conflicts}
    manifests_by_id = activation_valid_manifests_by_id(
        lifecycle_records=lifecycle_records,
        candidates_by_id=candidates_by_id,
        conflicts_by_id=conflicts_by_id,
    )
    provider_capability_names = dependency_satisfiable_provider_capability_names(manifests_by_id)
    records = tuple(
        preflight_record_for_lifecycle_record(
            lifecycle_record,
            candidate=candidates_by_id.get(lifecycle_record.plugin_id),
            conflict=conflicts_by_id.get(lifecycle_record.plugin_id),
            provider_capability_names=provider_capability_names,
        )
        for lifecycle_record in sorted(lifecycle_records, key=lambda record: record.plugin_id)
    )
    return PluginActivationPreflightReport(records=records)


def activation_valid_manifests_by_id(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    candidates_by_id: dict[str, ActivationManifestCandidate],
    conflicts_by_id: dict[str, SourceManifestConflict],
) -> dict[str, PluginManifest]:
    manifests: dict[str, PluginManifest] = {}
    for lifecycle_record in lifecycle_records:
        if lifecycle_record.state is not PluginLifecycleState.ENABLED:
            continue
        if lifecycle_record.plugin_id in conflicts_by_id:
            continue

        candidate = candidates_by_id.get(lifecycle_record.plugin_id)
        if (
            candidate is None
            or candidate.validation_error is not None
            or candidate.manifest is None
            or candidate.manifest.migrations
            or candidate.missing_migration_paths
        ):
            continue
        if candidate.manifest.id != lifecycle_record.plugin_id:
            continue
        if candidate.manifest.version != lifecycle_record.version:
            continue

        manifests[lifecycle_record.plugin_id] = candidate.manifest
    return manifests


def dependency_satisfiable_provider_capability_names(
    manifests_by_id: dict[str, PluginManifest],
) -> frozenset[str]:
    eligible_plugin_ids = set(manifests_by_id)
    for _ in range(len(manifests_by_id) + 1):
        provider_capability_names = provider_capability_names_for(
            eligible_plugin_ids,
            manifests_by_id,
        )
        next_eligible_plugin_ids = {
            plugin_id
            for plugin_id in eligible_plugin_ids
            if all(
                required_capability in provider_capability_names
                for required_capability in manifests_by_id[plugin_id].capabilities.requires
            )
        }
        if next_eligible_plugin_ids == eligible_plugin_ids:
            return provider_capability_names_for(eligible_plugin_ids, manifests_by_id)
        eligible_plugin_ids = next_eligible_plugin_ids
    return provider_capability_names_for(eligible_plugin_ids, manifests_by_id)


def provider_capability_names_for(
    plugin_ids: set[str],
    manifests_by_id: dict[str, PluginManifest],
) -> frozenset[str]:
    return frozenset(
        capability.name
        for plugin_id in plugin_ids
        for capability in manifests_by_id[plugin_id].capabilities.provides
    )


def preflight_record_for_lifecycle_record(
    lifecycle_record: PluginLifecycleRecord,
    *,
    candidate: ActivationManifestCandidate | None,
    conflict: SourceManifestConflict | None,
    provider_capability_names: frozenset[str],
) -> PluginActivationPreflightRecord:
    if lifecycle_record.state is not PluginLifecycleState.ENABLED:
        return PluginActivationPreflightRecord(
            plugin_id=lifecycle_record.plugin_id,
            lifecycle_state=lifecycle_record.state,
            eligible=False,
            blockers=(),
            lifecycle_version=lifecycle_record.version,
            manifest_version=None,
            manifest_path=None,
        )

    blockers: list[PluginActivationBlocker] = []
    manifest_version = None
    manifest_path = None

    if conflict is not None:
        blockers.append(
            PluginActivationBlocker(
                code=SOURCE_MANIFEST_CONFLICT,
                detail=(
                    f"source manifest conflict for {lifecycle_record.plugin_id}: "
                    f"{', '.join(conflict.manifest_paths)}"
                ),
            )
        )
    elif candidate is None:
        blockers.append(
            PluginActivationBlocker(
                code=SOURCE_MANIFEST_MISSING,
                detail=f"source manifest missing for {lifecycle_record.plugin_id}.",
            )
        )
    elif candidate.validation_error is not None:
        manifest_path = candidate.manifest_path
        blockers.append(
            PluginActivationBlocker(
                code=ACTIVATION_MANIFEST_INVALID,
                detail=candidate.validation_error,
            )
        )
    elif candidate.manifest is not None:
        manifest_path = candidate.manifest_path
        manifest_version = candidate.manifest.version
        if candidate.manifest.id != lifecycle_record.plugin_id:
            blockers.append(
                PluginActivationBlocker(
                    code=ACTIVATION_MANIFEST_INVALID,
                    detail=(
                        f"candidate plugin id {lifecycle_record.plugin_id} does not match "
                        f"manifest id {candidate.manifest.id}."
                    ),
                )
            )
        elif candidate.manifest_path != lifecycle_record.manifest_path:
            blockers.append(
                PluginActivationBlocker(
                    code=MANIFEST_PATH_MISMATCH,
                    detail=(
                        f"lifecycle manifest path {lifecycle_record.manifest_path} "
                        f"does not match candidate path {candidate.manifest_path}."
                    ),
                )
            )
        elif candidate.manifest.version != lifecycle_record.version:
            blockers.append(
                PluginActivationBlocker(
                    code=MANIFEST_VERSION_MISMATCH,
                    detail=(
                        f"lifecycle version {lifecycle_record.version} does not match "
                        f"manifest version {candidate.manifest.version}."
                    ),
                )
            )
        elif candidate.manifest.migrations:
            blockers.append(
                PluginActivationBlocker(
                    code=ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
                    detail=(
                        "This plugin release requires retired private database migrations. "
                        "Install a release that uses the selected instance storage contracts."
                    ),
                )
            )
        elif candidate.missing_migration_paths:
            blockers.extend(
                migration_file_blockers(
                    plugin_id=lifecycle_record.plugin_id,
                    missing_migration_paths=candidate.missing_migration_paths,
                )
            )
        else:
            blockers.extend(
                required_capability_blockers(
                    plugin_id=lifecycle_record.plugin_id,
                    manifest=candidate.manifest,
                    provider_capability_names=provider_capability_names,
                )
            )

    return PluginActivationPreflightRecord(
        plugin_id=lifecycle_record.plugin_id,
        lifecycle_state=lifecycle_record.state,
        eligible=not blockers,
        blockers=tuple(blockers),
        lifecycle_version=lifecycle_record.version,
        manifest_version=manifest_version,
        manifest_path=manifest_path,
    )


def migration_file_blockers(
    *,
    plugin_id: str,
    missing_migration_paths: tuple[str, ...],
) -> tuple[PluginActivationBlocker, ...]:
    return tuple(
        PluginActivationBlocker(
            code=ACTIVATION_MIGRATION_MISSING,
            detail=f"declared migration file missing for {plugin_id}: {path}.",
        )
        for path in missing_migration_paths
    )


def required_capability_blockers(
    *,
    plugin_id: str,
    manifest: PluginManifest,
    provider_capability_names: frozenset[str],
) -> tuple[PluginActivationBlocker, ...]:
    return tuple(
        PluginActivationBlocker(
            code=REQUIRED_CAPABILITY_UNAVAILABLE,
            detail=f"required capability unavailable for {plugin_id}: {capability_name}.",
        )
        for capability_name in manifest.capabilities.requires
        if capability_name not in provider_capability_names
    )
