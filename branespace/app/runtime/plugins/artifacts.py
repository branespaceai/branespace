from __future__ import annotations

import hashlib
import os
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.plugins.artifact_filesystem import (
    _STAGED_EXECUTABLE_MODE,
    _STAGED_FILE_MODE,
    _STAGING_DIRECTORY_MODE,
    RUNTIME_ARTIFACT_DIRECTORY_NAME,
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactIntegrityError,
    PluginRuntimeArtifactSourceError,
    _assert_path_stable,
    _assert_runtime_root_bound_to_maintenance,
    _assert_runtime_root_identity,
    _canonical_owned_directory,
    _create_temporary_stage,
    _discard_scratch_stage,
    _enter_live_runtime_maintenance,
    _file_fingerprint,
    _file_identity,
    _open_directory_chain,
    _open_directory_component,
    _open_runtime_root,
    _open_stable_directory,
    _read_stable_regular_file,
    _required_open_flag,
    _RuntimeRootHandle,
    _sweep_owned_darwin_scratch,
    _write_all,
    rename_directory_no_replace,
)
from branespace.bootstrap.storage.runtime import StorageMaintenanceCustody
from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES,
    MAX_RUNTIME_ARTIFACT_PATH_DEPTH,
    MAX_RUNTIME_ARTIFACT_PATHS,
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_runtime_artifact_revision,
    normalize_runtime_artifact_files,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_path,
    validate_runtime_artifact_paths,
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_DIRECTORY_MODE = 0o500
_MAX_STAGE_TREE_ENTRIES = MAX_RUNTIME_ARTIFACT_PATHS * MAX_RUNTIME_ARTIFACT_PATH_DEPTH


@dataclass(frozen=True, slots=True)
class StagedPluginRuntimeArtifact:
    plugin_id: str
    runtime_artifact_revision: str
    root_path: Path
    artifacts: tuple[RuntimeArtifactFile, ...]


@dataclass(frozen=True, slots=True)
class PluginRuntimeArtifactSnapshot:
    plugin_id: str
    runtime_artifact_revision: str
    root_path: Path
    artifacts: tuple[RuntimeArtifactFile, ...]
    contents: tuple[tuple[str, bytes], ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _InspectedRuntimeArtifactStage:
    artifacts: tuple[RuntimeArtifactFile, ...]
    contents: tuple[tuple[str, bytes], ...]
    identities: frozenset[tuple[int, int]] = frozenset()


@dataclass(slots=True)
class _TreeScanState:
    entry_count: int = 0
    file_count: int = 0
    aggregate_bytes: int = 0
    identities: set[tuple[int, int]] = field(default_factory=set)


def plugin_runtime_source_revision(
    *, plugin_id: str, source_root: Path, artifact_paths: Sequence[str]
) -> str:
    """Measure declared source files with the staging rules, without publishing a stage."""
    plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    paths = validate_runtime_artifact_paths(artifact_paths)
    root = _absolute_path(source_root)
    if sys.platform == "win32":
        from branespace.app.runtime.plugins.artifact_windows import source_files

        files = source_files(root, paths)
    else:
        files, _, _ = _capture_verified_source_files(source_root=root, artifact_paths=paths)
    return derive_runtime_artifact_revision(plugin_id=plugin_id, artifacts=files)


def stage_plugin_runtime_artifacts(
    *,
    app_home: Path,
    plugin_id: str,
    source_root: Path,
    artifact_paths: Sequence[str],
) -> StagedPluginRuntimeArtifact:
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_paths = validate_runtime_artifact_paths(artifact_paths)
    if not normalized_paths:
        raise RuntimeArtifactValidationError(
            "at least one runtime artifact path is required for staging."
        )

    selected_home = _absolute_path(app_home)
    selected_source_root = _absolute_path(source_root)
    if sys.platform == "win32":
        from branespace.app.runtime.plugins.artifact_windows import stage

        try:
            staged = stage(
                app_home=selected_home,
                plugin_id=normalized_plugin_id,
                source_root=selected_source_root,
                artifact_paths=normalized_paths,
            )
        except OSError as exc:
            raise PluginRuntimeArtifactError(
                "Windows runtime artifact staging failed closed."
            ) from exc
        return StagedPluginRuntimeArtifact(
            normalized_plugin_id,
            staged.revision,
            selected_home
            / RUNTIME_ARTIFACT_DIRECTORY_NAME
            / staged.revision.removeprefix("sha256:"),
            staged.artifacts,
        )
    with _open_runtime_root(selected_home, create=True, exclusive=True) as runtime_root:
        _sweep_owned_darwin_scratch(runtime_root.root_descriptor)
        temporary_name, temporary_descriptor, temp_identity = _create_temporary_stage(
            runtime_root.root_descriptor
        )
        try:
            created_directories: set[tuple[str, ...]] = set()
            artifacts, _, _ = _capture_verified_source_files(
                source_root=selected_source_root,
                artifact_paths=normalized_paths,
                stage_descriptor=temporary_descriptor,
                created_directories=created_directories,
            )
            revision = derive_runtime_artifact_revision(
                plugin_id=normalized_plugin_id,
                artifacts=artifacts,
            )
            destination_name = revision.removeprefix("sha256:")
            defer_root_seal = sys.platform == "darwin"
            _seal_stage(
                stage_descriptor=temporary_descriptor,
                directory_paths=created_directories,
                seal_root=not defer_root_seal,
            )
            verified_temporary = _inspect_stage_descriptor_snapshot(
                stage_descriptor=temporary_descriptor,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
                expected_root_mode=_STAGING_DIRECTORY_MODE if defer_root_seal else _DIRECTORY_MODE,
                capture_contents=False,
            ).artifacts
            if verified_temporary != artifacts:
                raise PluginRuntimeArtifactIntegrityError(
                    "temporary runtime artifact stage does not match captured source."
                )

            existing = _inspect_stage_by_name(
                runtime_root=runtime_root,
                stage_name=destination_name,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
                expected_artifacts=artifacts,
                capture_contents=False,
                missing_is_none=True,
            )
            if existing is not None:
                _assert_runtime_root_identity(runtime_root)
                return _stage_result(
                    runtime_root=runtime_root,
                    plugin_id=normalized_plugin_id,
                    revision=revision,
                    artifacts=existing.artifacts,
                )

            published = rename_directory_no_replace(
                parent_descriptor=runtime_root.root_descriptor,
                source_name=temporary_name,
                destination_name=destination_name,
                error_type=PluginRuntimeArtifactIntegrityError,
                unavailable_message="atomic no-replace runtime artifact publication is unavailable.",
                failed_message="atomic runtime artifact publication failed closed.",
            )
            if published:
                try:
                    if defer_root_seal:
                        os.fchmod(temporary_descriptor, _DIRECTORY_MODE)
                        os.fsync(temporary_descriptor)
                    os.fsync(runtime_root.root_descriptor)
                except OSError as exc:
                    raise PluginRuntimeArtifactError(
                        f"runtime artifact stage {revision} was published but post-rename "
                        "sealing or fsync failed; verify or recover before use."
                    ) from exc

            verified = _inspect_stage_by_name(
                runtime_root=runtime_root,
                stage_name=destination_name,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
                expected_artifacts=artifacts,
                capture_contents=False,
                missing_is_none=False,
            )
            if verified is None:
                raise PluginRuntimeArtifactIntegrityError(
                    "published runtime artifact stage is missing."
                )
            if published:
                published_stat = os.stat(
                    destination_name,
                    dir_fd=runtime_root.root_descriptor,
                    follow_symlinks=False,
                )
                if _file_identity(published_stat) != temp_identity:
                    raise PluginRuntimeArtifactIntegrityError(
                        "published runtime artifact stage identity changed during sealing."
                    )
            _assert_runtime_root_identity(runtime_root)
            return _stage_result(
                runtime_root=runtime_root,
                plugin_id=normalized_plugin_id,
                revision=revision,
                artifacts=verified.artifacts,
            )
        except RuntimeArtifactValidationError, PluginRuntimeArtifactError:
            raise
        except OSError as exc:
            raise PluginRuntimeArtifactError("runtime artifact staging failed closed.") from exc
        finally:
            try:
                os.close(temporary_descriptor)
            finally:
                _discard_scratch_stage(
                    runtime_root.root_descriptor,
                    temporary_name,
                    expected_identity=temp_identity,
                    suppress_errors=True,
                )


def _read_verified_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
    capture_contents: bool,
    operation: str,
) -> PluginRuntimeArtifactSnapshot:
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_revision = validate_runtime_artifact_digest(runtime_artifact_revision)
    selected_home = _absolute_path(app_home)
    stage_name = normalized_revision.removeprefix("sha256:")
    if sys.platform == "win32":
        from branespace.app.runtime.plugins.artifact_windows import snapshot

        try:
            captured = snapshot(
                app_home=selected_home,
                plugin_id=normalized_plugin_id,
                revision=normalized_revision,
                capture_contents=capture_contents,
            )
        except OSError as exc:
            raise PluginRuntimeArtifactIntegrityError(
                f"Windows runtime artifact {operation} failed closed."
            ) from exc
        return PluginRuntimeArtifactSnapshot(
            normalized_plugin_id,
            normalized_revision,
            selected_home / RUNTIME_ARTIFACT_DIRECTORY_NAME / stage_name,
            captured.artifacts,
            captured.contents if capture_contents else (),
        )
    try:
        with _open_runtime_root(selected_home, create=False, exclusive=False) as runtime_root:
            inspected = _inspect_stage_by_name(
                runtime_root=runtime_root,
                stage_name=stage_name,
                plugin_id=normalized_plugin_id,
                expected_revision=normalized_revision,
                expected_artifacts=None,
                missing_is_none=False,
                capture_contents=capture_contents,
            )
            if inspected is None:
                raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.")
            _assert_runtime_root_identity(runtime_root)
            return PluginRuntimeArtifactSnapshot(
                plugin_id=normalized_plugin_id,
                runtime_artifact_revision=normalized_revision,
                root_path=runtime_root.root_path / stage_name,
                artifacts=inspected.artifacts,
                contents=inspected.contents,
            )
    except RuntimeArtifactValidationError, PluginRuntimeArtifactError:
        raise
    except OSError as exc:
        raise PluginRuntimeArtifactIntegrityError(
            f"runtime artifact stage {operation} failed closed."
        ) from exc


def verify_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
) -> StagedPluginRuntimeArtifact:
    verified = _read_verified_stage(
        app_home=app_home,
        plugin_id=plugin_id,
        runtime_artifact_revision=runtime_artifact_revision,
        capture_contents=False,
        operation="verification",
    )
    return StagedPluginRuntimeArtifact(
        plugin_id=verified.plugin_id,
        runtime_artifact_revision=verified.runtime_artifact_revision,
        root_path=verified.root_path,
        artifacts=verified.artifacts,
    )


def snapshot_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
) -> PluginRuntimeArtifactSnapshot:
    return _read_verified_stage(
        app_home=app_home,
        plugin_id=plugin_id,
        runtime_artifact_revision=runtime_artifact_revision,
        capture_contents=True,
        operation="snapshot",
    )


def resolve_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
) -> Path:
    return verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=plugin_id,
        runtime_artifact_revision=runtime_artifact_revision,
    ).root_path


def recover_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
    source_root: Path,
    artifact_paths: Sequence[str],
    custody: StorageMaintenanceCustody | None = None,
) -> StagedPluginRuntimeArtifact:
    """Repair one unsealed POSIX stage under live exclusive stopped-node maintenance."""
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_revision = validate_runtime_artifact_digest(runtime_artifact_revision)
    normalized_paths = validate_runtime_artifact_paths(artifact_paths)
    if not normalized_paths:
        raise RuntimeArtifactValidationError(
            "at least one runtime artifact path is required for recovery."
        )
    if sys.platform == "win32":
        raise PluginRuntimeArtifactError(
            "POSIX runtime artifact stage seal recovery is unavailable on Windows."
        )
    with _enter_live_runtime_maintenance(app_home, custody) as (selected_home, active_custody):
        selected_source_root = _canonical_owned_directory(
            source_root,
            error_type=PluginRuntimeArtifactSourceError,
            message="runtime artifact source root must be a stable directory.",
        )
        allowed_in_home = (
            selected_home / "data" / "registry-acquisition" / "packages",
            selected_home / "plugins",
        )
        in_allowed_home_root = any(
            selected_source_root != root and selected_source_root.is_relative_to(root)
            for root in allowed_in_home
        )
        if (
            selected_source_root == selected_home
            or selected_home.is_relative_to(selected_source_root)
            or (selected_source_root.is_relative_to(selected_home) and not in_allowed_home_root)
        ):
            raise PluginRuntimeArtifactSourceError(
                "recovery source root must be independent of the target runtime artifact store."
            )
        source_artifacts, source_contents, source_identities = _capture_verified_source_files(
            source_root=selected_source_root,
            artifact_paths=normalized_paths,
        )
        if (
            derive_runtime_artifact_revision(
                plugin_id=normalized_plugin_id,
                artifacts=source_artifacts,
            )
            != normalized_revision
        ):
            raise PluginRuntimeArtifactIntegrityError(
                "recovery source does not match the pinned runtime artifact revision."
            )
        stage_name = normalized_revision.removeprefix("sha256:")
        try:
            with _open_runtime_root(selected_home, create=False, exclusive=True) as runtime_root:
                _assert_runtime_root_bound_to_maintenance(runtime_root, active_custody)
                inspected = _inspect_stage_by_name(
                    runtime_root=runtime_root,
                    stage_name=stage_name,
                    plugin_id=normalized_plugin_id,
                    expected_revision=normalized_revision,
                    expected_artifacts=source_artifacts,
                    missing_is_none=False,
                    capture_contents=True,
                    expected_contents=source_contents,
                    forbidden_identities=source_identities,
                    seal_with_maintenance=active_custody,
                )
                if inspected is None:
                    raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.")
                return _stage_result(
                    runtime_root=runtime_root,
                    plugin_id=normalized_plugin_id,
                    revision=normalized_revision,
                    artifacts=inspected.artifacts,
                )
        except CoreStorageUnavailable, RuntimeArtifactValidationError, PluginRuntimeArtifactError:
            raise
        except OSError as exc:
            raise PluginRuntimeArtifactError(
                "runtime artifact stage recovery failed closed."
            ) from exc


def _capture_verified_source_files(
    *,
    source_root: Path,
    artifact_paths: tuple[str, ...],
    stage_descriptor: int | None = None,
    created_directories: set[tuple[str, ...]] | None = None,
) -> tuple[
    tuple[RuntimeArtifactFile, ...],
    tuple[tuple[str, bytes], ...],
    frozenset[tuple[int, int]],
]:
    source_descriptor, source_fingerprint = _open_stable_directory(
        source_root,
        error_type=PluginRuntimeArtifactSourceError,
        message="runtime artifact source root must be a stable directory.",
    )
    artifacts: list[RuntimeArtifactFile] = []
    contents: list[tuple[str, bytes]] = []
    identities: set[tuple[int, int]] = {_file_identity(source_fingerprint)}
    aggregate_bytes = 0
    try:
        for artifact_path in artifact_paths:
            components = tuple(artifact_path.split("/"))
            with _open_directory_chain(
                root_descriptor=source_descriptor,
                components=components[:-1],
                error_type=PluginRuntimeArtifactSourceError,
                message="runtime artifact source path must be stable and contain no links.",
            ) as parent_descriptor:
                identities.add(_file_identity(os.fstat(parent_descriptor)))
                content, source_stat = _read_stable_regular_file(
                    parent_descriptor=parent_descriptor,
                    name=components[-1],
                    error_type=PluginRuntimeArtifactSourceError,
                    message="runtime artifact source must be a stable regular file.",
                    require_stage_mode=False,
                    maximum_operation_bytes=(
                        MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES - aggregate_bytes
                    ),
                    operation_limit_message=(
                        "runtime artifact aggregate size exceeds "
                        f"{MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES} bytes."
                    ),
                )
            identities.add(_file_identity(source_stat))
            aggregate_bytes += len(content)
            if aggregate_bytes > MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES:
                raise PluginRuntimeArtifactSourceError(
                    "runtime artifact aggregate size exceeds "
                    f"{MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES} bytes."
                )
            executable = bool(source_stat.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
            artifact = RuntimeArtifactFile(
                path=artifact_path,
                executable=executable,
                size_bytes=len(content),
                content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
            )
            if stage_descriptor is not None and created_directories is not None:
                _write_stage_file(
                    stage_descriptor=stage_descriptor,
                    components=components,
                    content=content,
                    executable=executable,
                    created_directories=created_directories,
                )
            else:
                contents.append((artifact_path, content))
            artifacts.append(artifact)

        _assert_path_stable(
            source_root,
            source_descriptor,
            source_fingerprint,
            error_type=PluginRuntimeArtifactSourceError,
            message="runtime artifact source root changed during staging.",
        )
    finally:
        os.close(source_descriptor)
    return (
        normalize_runtime_artifact_files(artifacts),
        tuple(sorted(contents, key=lambda item: item[0])),
        frozenset(identities),
    )


def _write_stage_file(
    *,
    stage_descriptor: int,
    components: tuple[str, ...],
    content: bytes,
    executable: bool,
    created_directories: set[tuple[str, ...]],
) -> None:
    parent_descriptor = os.dup(stage_descriptor)
    traversed: list[str] = []
    try:
        for component in components[:-1]:
            traversed.append(component)
            relative_directory = tuple(traversed)
            try:
                os.mkdir(component, _STAGING_DIRECTORY_MODE, dir_fd=parent_descriptor)
                created_directories.add(relative_directory)
            except FileExistsError:
                pass
            next_descriptor = _open_directory_component(
                parent_descriptor=parent_descriptor,
                name=component,
                error_type=PluginRuntimeArtifactIntegrityError,
                message="temporary runtime artifact stage contains an invalid directory.",
            )
            os.close(parent_descriptor)
            parent_descriptor = next_descriptor

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_CLOEXEC", 0)
        flags |= _required_open_flag("O_NOFOLLOW")
        descriptor = os.open(
            components[-1],
            flags,
            0o600,
            dir_fd=parent_descriptor,
        )
        try:
            _write_all(descriptor, content)
            expected_mode = _STAGED_EXECUTABLE_MODE if executable else _STAGED_FILE_MODE
            os.fchmod(descriptor, expected_mode)
            os.fsync(descriptor)
            written = os.fstat(descriptor)
            if not stat.S_ISREG(written.st_mode) or written.st_size != len(content):
                raise PluginRuntimeArtifactIntegrityError(
                    "temporary runtime artifact file could not be verified."
                )
        finally:
            os.close(descriptor)
    finally:
        os.close(parent_descriptor)


def _seal_stage(
    *,
    stage_descriptor: int,
    directory_paths: set[tuple[str, ...]],
    seal_root: bool = True,
) -> None:
    for components in sorted(directory_paths, key=lambda value: (-len(value), value)):
        with _open_directory_chain(
            root_descriptor=stage_descriptor,
            components=components,
            error_type=PluginRuntimeArtifactIntegrityError,
            message="temporary runtime artifact stage contains an invalid directory.",
            verify_after=False,
        ) as descriptor:
            os.fchmod(descriptor, _DIRECTORY_MODE)
            os.fsync(descriptor)
    if seal_root:
        os.fchmod(stage_descriptor, _DIRECTORY_MODE)
    os.fsync(stage_descriptor)


def _inspect_stage_by_name(
    *,
    runtime_root: _RuntimeRootHandle,
    stage_name: str,
    plugin_id: str,
    expected_revision: str,
    expected_artifacts: tuple[RuntimeArtifactFile, ...] | None,
    missing_is_none: bool,
    capture_contents: bool = True,
    expected_contents: tuple[tuple[str, bytes], ...] | None = None,
    forbidden_identities: frozenset[tuple[int, int]] = frozenset(),
    seal_with_maintenance: StorageMaintenanceCustody | None = None,
) -> _InspectedRuntimeArtifactStage | None:
    try:
        before = os.stat(stage_name, dir_fd=runtime_root.root_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        if missing_is_none:
            return None
        raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.") from None
    if not stat.S_ISDIR(before.st_mode) or (
        seal_with_maintenance is not None
        and (before.st_uid != os.geteuid() or before.st_dev != runtime_root.root_identity[0])
    ):
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage must be a stable directory."
        )

    descriptor = _open_directory_component(
        parent_descriptor=runtime_root.root_descriptor,
        name=stage_name,
        error_type=PluginRuntimeArtifactIntegrityError,
        message="runtime artifact stage must be a stable directory.",
    )
    try:
        opened = os.fstat(descriptor)
        if _file_fingerprint(before) != _file_fingerprint(opened):
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact stage must be a stable directory."
            )
        root_mode = _DIRECTORY_MODE
        if seal_with_maintenance is not None:
            root_mode = stat.S_IMODE(opened.st_mode)
            if (
                opened.st_uid != os.geteuid()
                or opened.st_dev != runtime_root.root_identity[0]
                or root_mode not in {_DIRECTORY_MODE, _STAGING_DIRECTORY_MODE}
            ):
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage root has invalid type or mode."
                )
        inspected = _inspect_stage_descriptor_snapshot(
            stage_descriptor=descriptor,
            plugin_id=plugin_id,
            expected_revision=expected_revision,
            expected_root_mode=root_mode,
            capture_contents=capture_contents,
        )
        if forbidden_identities and not inspected.identities.isdisjoint(forbidden_identities):
            raise PluginRuntimeArtifactSourceError(
                "recovery source shares filesystem entries with the target runtime artifact stage."
            )
        if expected_artifacts is not None and inspected.artifacts != expected_artifacts:
            raise PluginRuntimeArtifactIntegrityError(
                "existing runtime artifact stage does not match captured source."
            )
        if expected_contents is not None and inspected.contents != expected_contents:
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact stage does not match verified recovery source."
            )
        after_descriptor = os.fstat(descriptor)
        try:
            after_path = os.stat(
                stage_name,
                dir_fd=runtime_root.root_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact stage changed during verification."
            ) from None
        if _file_fingerprint(opened) != _file_fingerprint(after_descriptor) or _file_fingerprint(
            opened
        ) != _file_fingerprint(after_path):
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact stage changed during verification."
            )
        if seal_with_maintenance is not None:
            _assert_runtime_root_bound_to_maintenance(runtime_root, seal_with_maintenance)
            if root_mode == _STAGING_DIRECTORY_MODE:
                try:
                    os.fchmod(descriptor, _DIRECTORY_MODE)
                    os.fsync(descriptor)
                    os.fsync(runtime_root.root_descriptor)
                    sealed_stat = os.fstat(descriptor)
                except OSError as exc:
                    raise PluginRuntimeArtifactError(
                        f"runtime artifact stage {expected_revision} encountered an I/O error "
                        "during recovery seal; inspect stage state."
                    ) from exc
                if stat.S_IMODE(sealed_stat.st_mode) != _DIRECTORY_MODE or _file_identity(
                    sealed_stat
                ) != _file_identity(opened):
                    raise PluginRuntimeArtifactError(
                        f"runtime artifact stage {expected_revision} seal mode could not be "
                        "confirmed after recovery."
                    )
        return inspected
    finally:
        os.close(descriptor)


def _inspect_stage_descriptor_snapshot(
    *,
    stage_descriptor: int,
    plugin_id: str,
    expected_revision: str,
    expected_root_mode: int = _DIRECTORY_MODE,
    capture_contents: bool = True,
) -> _InspectedRuntimeArtifactStage:
    state = _TreeScanState()
    artifacts: list[RuntimeArtifactFile] = []
    contents: list[tuple[str, bytes]] = []
    root_stat = os.fstat(stage_descriptor)
    if not stat.S_ISDIR(root_stat.st_mode) or stat.S_IMODE(root_stat.st_mode) != expected_root_mode:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage root has invalid type or mode."
        )
    _scan_stage_directory(
        descriptor=stage_descriptor,
        prefix=(),
        state=state,
        artifacts=artifacts,
        contents=contents,
        expected_root_mode=expected_root_mode,
        capture_contents=capture_contents,
    )
    normalized = normalize_runtime_artifact_files(artifacts)
    if not normalized:
        raise PluginRuntimeArtifactIntegrityError("runtime artifact stage must not be empty.")
    actual_revision = derive_runtime_artifact_revision(plugin_id=plugin_id, artifacts=normalized)
    if actual_revision != expected_revision:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage revision does not match the pinned revision."
        )
    return _InspectedRuntimeArtifactStage(
        artifacts=normalized,
        contents=tuple(sorted(contents, key=lambda item: item[0])) if capture_contents else (),
        identities=frozenset(state.identities),
    )


def _scan_stage_directory(
    *,
    descriptor: int,
    prefix: tuple[str, ...],
    state: _TreeScanState,
    artifacts: list[RuntimeArtifactFile],
    contents: list[tuple[str, bytes]],
    expected_root_mode: int = _DIRECTORY_MODE,
    capture_contents: bool = True,
) -> int:
    before = os.fstat(descriptor)
    expected_mode = expected_root_mode if not prefix else _DIRECTORY_MODE
    if not stat.S_ISDIR(before.st_mode) or stat.S_IMODE(before.st_mode) != expected_mode:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage directory has invalid type or mode."
        )
    state.identities.add(_file_identity(before))

    contained_files = 0
    with os.scandir(descriptor) as entries:
        for entry in entries:
            state.entry_count += 1
            if state.entry_count > _MAX_STAGE_TREE_ENTRIES:
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage exceeds the bounded tree size."
                )
            name = entry.name
            if not isinstance(name, str):
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage contains an invalid path."
                )
            candidate_components = prefix + (name,)
            candidate_path = "/".join(candidate_components)
            try:
                validate_runtime_artifact_path(candidate_path)
                entry_stat = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            except (RuntimeArtifactValidationError, OSError) as exc:
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage contains an invalid path."
                ) from exc

            if stat.S_ISDIR(entry_stat.st_mode):
                if len(candidate_components) >= MAX_RUNTIME_ARTIFACT_PATH_DEPTH:
                    raise PluginRuntimeArtifactIntegrityError(
                        "runtime artifact stage exceeds the path-depth limit."
                    )
                child_descriptor = _open_directory_component(
                    parent_descriptor=descriptor,
                    name=name,
                    error_type=PluginRuntimeArtifactIntegrityError,
                    message="runtime artifact stage contains an unstable directory.",
                )
                try:
                    child_opened = os.fstat(child_descriptor)
                    if _file_fingerprint(entry_stat) != _file_fingerprint(child_opened):
                        raise PluginRuntimeArtifactIntegrityError(
                            "runtime artifact stage contains an unstable directory."
                        )
                    nested_files = _scan_stage_directory(
                        descriptor=child_descriptor,
                        prefix=candidate_components,
                        state=state,
                        artifacts=artifacts,
                        contents=contents,
                        capture_contents=capture_contents,
                    )
                    child_after = os.fstat(child_descriptor)
                    child_path_after = os.stat(
                        name,
                        dir_fd=descriptor,
                        follow_symlinks=False,
                    )
                    if _file_fingerprint(child_opened) != _file_fingerprint(
                        child_after
                    ) or _file_fingerprint(child_opened) != _file_fingerprint(child_path_after):
                        raise PluginRuntimeArtifactIntegrityError(
                            "runtime artifact stage directory changed during verification."
                        )
                finally:
                    os.close(child_descriptor)
                if nested_files == 0:
                    raise PluginRuntimeArtifactIntegrityError(
                        "runtime artifact stage contains an extra empty directory."
                    )
                contained_files += nested_files
                continue

            if not stat.S_ISREG(entry_stat.st_mode):
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage contains a non-regular entry."
                )
            state.file_count += 1
            if state.file_count > MAX_RUNTIME_ARTIFACT_PATHS:
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage exceeds the file-count limit."
                )
            content, file_stat = _read_stable_regular_file(
                parent_descriptor=descriptor,
                name=name,
                error_type=PluginRuntimeArtifactIntegrityError,
                message="runtime artifact stage contains an unstable file.",
                require_stage_mode=True,
                maximum_operation_bytes=(
                    MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES - state.aggregate_bytes
                ),
                operation_limit_message=(
                    "runtime artifact stage exceeds the aggregate byte limit."
                ),
            )
            state.aggregate_bytes += len(content)
            if state.aggregate_bytes > MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES:
                raise PluginRuntimeArtifactIntegrityError(
                    "runtime artifact stage exceeds the aggregate byte limit."
                )
            state.identities.add(_file_identity(file_stat))
            executable = stat.S_IMODE(file_stat.st_mode) == _STAGED_EXECUTABLE_MODE
            artifacts.append(
                RuntimeArtifactFile(
                    path=candidate_path,
                    executable=executable,
                    size_bytes=len(content),
                    content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
                )
            )
            if capture_contents:
                contents.append((candidate_path, content))
            contained_files += 1

    after = os.fstat(descriptor)
    if _file_fingerprint(before) != _file_fingerprint(after):
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage directory changed during verification."
        )
    return contained_files


def _stage_result(
    *,
    runtime_root: _RuntimeRootHandle,
    plugin_id: str,
    revision: str,
    artifacts: tuple[RuntimeArtifactFile, ...],
) -> StagedPluginRuntimeArtifact:
    return StagedPluginRuntimeArtifact(
        plugin_id=plugin_id,
        runtime_artifact_revision=revision,
        root_path=runtime_root.root_path / revision.removeprefix("sha256:"),
        artifacts=artifacts,
    )


def _absolute_path(value: Path) -> Path:
    return Path(value).expanduser().absolute()
