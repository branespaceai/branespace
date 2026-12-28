from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import (
    load_plugin_manifest,
    resolve_source_path,
    source_path_for_io,
)
from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)


def discover_source_plugins(source_roots: Iterable[str | Path]) -> SourcePluginDiscovery:
    records: list[SourcePluginRecord] = []
    errors: list[SourceManifestError] = []

    roots: set[Path] = set()
    configured_roots = tuple(
        sorted((Path(root).expanduser() for root in source_roots), key=lambda path: str(path))
    )
    for configured_root in configured_roots:
        try:
            root = resolve_source_path(configured_root)
        except OSError:
            errors.append(
                SourceManifestError(
                    source_root=str(configured_root),
                    manifest_path=str(configured_root),
                    message="source root is not a directory",
                )
            )
            continue
        if not source_path_for_io(root).is_dir():
            errors.append(
                SourceManifestError(
                    source_root=str(configured_root),
                    manifest_path=str(configured_root),
                    message="source root is not a directory",
                )
            )
            continue
        roots.add(root)

    for directory in sorted(roots, key=lambda path: str(path)):
        paths = source_manifest_paths(directory)
        root = directory
        if source_path_for_io(directory / "plugin.json").is_file():
            from branespace.app.runtime.desktop import catalog

            # Only exact members of the running, release-verified desktop inventory
            # retain their original catalog identity when selected individually.
            if (
                directory.parent.parent == catalog.packaged_catalog_path()
                and directory in catalog.verified_starter_directories()
            ):
                root = directory.parent.parent
                paths = (directory / "plugin.json",)
        for manifest_path in paths:
            try:
                manifest_path = resolve_source_path(manifest_path)
                if (
                    not manifest_path.is_relative_to(directory)
                    or not source_path_for_io(manifest_path).is_file()
                ):
                    raise OSError("source manifest resolves outside source root")
                manifest = load_plugin_manifest(
                    manifest_path,
                    phase=ManifestValidationPhase.SOURCE,
                )
            except (OSError, PluginManifestValidationError) as exc:
                errors.append(
                    SourceManifestError(
                        source_root=str(root),
                        manifest_path=str(manifest_path),
                        message=str(exc),
                    )
                )
                continue

            records.append(
                SourcePluginRecord(
                    source_root=str(root),
                    manifest_path=str(manifest_path),
                    manifest=manifest,
                )
            )

    conflicts = source_manifest_conflicts(records)
    conflict_ids = {conflict.canonical_id for conflict in conflicts}
    unique_records = tuple(record for record in records if record.manifest.id not in conflict_ids)

    return SourcePluginDiscovery(
        records=unique_records,
        errors=tuple(errors),
        conflicts=tuple(conflicts),
    )


def discover_activation_manifest_candidates(
    source_discovery: SourcePluginDiscovery,
) -> tuple[ActivationManifestCandidate, ...]:
    candidates: list[ActivationManifestCandidate] = []
    for record in source_discovery.records:
        try:
            manifest = load_plugin_manifest(
                record.manifest_path,
                phase=ManifestValidationPhase.ACTIVATION,
            )
        except (OSError, PluginManifestValidationError) as exc:
            candidates.append(
                ActivationManifestCandidate(
                    plugin_id=record.manifest.id,
                    manifest_path=record.manifest_path,
                    validation_error=str(exc),
                )
            )
            continue

        candidates.append(
            ActivationManifestCandidate(
                plugin_id=record.manifest.id,
                manifest_path=record.manifest_path,
                manifest=manifest,
                missing_migration_paths=missing_migration_paths_for(
                    manifest_path=Path(record.manifest_path),
                    migration_paths=manifest.migrations,
                ),
            )
        )

    return tuple(candidates)


def missing_migration_paths_for(
    *,
    manifest_path: Path,
    migration_paths: Iterable[str],
) -> tuple[str, ...]:
    manifest_dir = manifest_path.parent
    missing_paths = []
    for migration_path in migration_paths:
        candidate_path = manifest_dir / migration_path
        if not source_path_for_io(candidate_path).is_file():
            missing_paths.append(str(candidate_path))
    return tuple(missing_paths)


def source_manifest_paths(root: Path) -> tuple[Path, ...]:
    io_root = source_path_for_io(root)
    paths = list(io_root.glob("*/plugin.json"))
    for group in io_root.glob("*"):
        manifest = group / "plugin.json"
        if (
            group.is_dir()
            and not group.is_symlink()
            and not manifest.exists()
            and not manifest.is_symlink()
        ):
            paths.extend(group.glob("*/plugin.json"))
    if io_root != root:
        # Expose exactly the original root spelling. Discard entries for which
        # extended Win32 syntax would change component or namespace semantics.
        ordinary_paths = []
        for path in paths:
            candidate = root / path.relative_to(io_root)
            if source_path_for_io(candidate) == path:
                ordinary_paths.append(candidate)
        paths = ordinary_paths
    return tuple(sorted(paths, key=lambda path: str(path)))


def source_manifest_conflicts(
    records: Iterable[SourcePluginRecord],
) -> tuple[SourceManifestConflict, ...]:
    paths_by_id: dict[str, list[str]] = defaultdict(list)
    for record in records:
        paths_by_id[record.manifest.id].append(record.manifest_path)

    return tuple(
        SourceManifestConflict(canonical_id=canonical_id, manifest_paths=tuple(paths))
        for canonical_id, paths in sorted(paths_by_id.items())
        if len(paths) > 1
    )


def map_source_errors[T](errors: Iterable, build: Callable[..., T]) -> tuple[T, ...]:
    return tuple(
        build(manifest_path=error.manifest_path, message=error.message) for error in errors
    )


def map_source_conflicts[T](conflicts: Iterable, build: Callable[..., T]) -> tuple[T, ...]:
    return tuple(
        build(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)
        for conflict in conflicts
    )
