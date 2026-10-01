from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import secrets
import stat
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.plugins.artifact_filesystem import (
    _STAGED_EXECUTABLE_MODE,
    _STAGED_FILE_MODE,
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactIntegrityError,
    PluginRuntimeArtifactSourceError,
    _assert_directory_path_stable,
    _file_fingerprint,
    _file_identity,
    _open_directory_chain,
    _open_directory_component,
    _open_stable_directory,
    _read_stable_regular_file,
    _required_open_flag,
)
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

RUNTIME_ARTIFACT_DIRECTORY_NAME = "runtime_artifacts"

_DIRECTORY_MODE = 0o500
_RUNTIME_ROOT_MODE = 0o700
_STAGING_DIRECTORY_MODE = 0o700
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


@dataclass(slots=True)
class _TreeScanState:
    entry_count: int = 0
    file_count: int = 0
    aggregate_bytes: int = 0


@dataclass(frozen=True, slots=True)
class _RuntimeRootHandle:
    app_home: Path
    app_home_descriptor: int
    app_home_identity: tuple[int, int]
    root_path: Path
    root_descriptor: int
    root_identity: tuple[int, int]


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
    with _open_runtime_root(selected_home, create=True) as runtime_root:
        temporary_name, temporary_descriptor = _create_temporary_stage(runtime_root.root_descriptor)
        temporary_exists = True
        created_directories: set[tuple[str, ...]] = set()
        try:
            artifacts = _stage_source_files(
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
            _seal_stage(
                stage_descriptor=temporary_descriptor,
                directory_paths=created_directories,
            )
            verified_temporary = _inspect_stage_descriptor(
                stage_descriptor=temporary_descriptor,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
            )
            if verified_temporary != artifacts:
                raise PluginRuntimeArtifactIntegrityError(
                    "temporary runtime artifact stage does not match captured source."
                )

            existing = _verify_stage_by_name(
                runtime_root=runtime_root,
                stage_name=destination_name,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
                expected_artifacts=artifacts,
                missing_is_none=True,
            )
            if existing is not None:
                _assert_runtime_root_identity(runtime_root)
                return _stage_result(
                    runtime_root=runtime_root,
                    plugin_id=normalized_plugin_id,
                    revision=revision,
                    artifacts=existing,
                )

            published = _rename_directory_no_replace(
                parent_descriptor=runtime_root.root_descriptor,
                source_name=temporary_name,
                destination_name=destination_name,
            )
            if published:
                temporary_exists = False
                os.fsync(runtime_root.root_descriptor)

            verified = _verify_stage_by_name(
                runtime_root=runtime_root,
                stage_name=destination_name,
                plugin_id=normalized_plugin_id,
                expected_revision=revision,
                expected_artifacts=artifacts,
                missing_is_none=False,
            )
            if verified is None:
                raise PluginRuntimeArtifactIntegrityError(
                    "published runtime artifact stage is missing."
                )
            _assert_runtime_root_identity(runtime_root)
            return _stage_result(
                runtime_root=runtime_root,
                plugin_id=normalized_plugin_id,
                revision=revision,
                artifacts=verified,
            )
        except RuntimeArtifactValidationError, PluginRuntimeArtifactError:
            raise
        except OSError as exc:
            raise PluginRuntimeArtifactError("runtime artifact staging failed closed.") from exc
        finally:
            os.close(temporary_descriptor)
            if temporary_exists:
                _discard_tree_safely(runtime_root.root_descriptor, temporary_name)


def verify_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
) -> StagedPluginRuntimeArtifact:
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_revision = validate_runtime_artifact_digest(runtime_artifact_revision)
    selected_home = _absolute_path(app_home)
    if sys.platform == "win32":
        from branespace.app.runtime.plugins.artifact_windows import snapshot

        try:
            verified = snapshot(
                app_home=selected_home,
                plugin_id=normalized_plugin_id,
                revision=normalized_revision,
                capture_contents=False,
            )
        except OSError as exc:
            raise PluginRuntimeArtifactIntegrityError(
                "Windows runtime artifact verification failed closed."
            ) from exc
        return StagedPluginRuntimeArtifact(
            normalized_plugin_id,
            normalized_revision,
            selected_home
            / RUNTIME_ARTIFACT_DIRECTORY_NAME
            / normalized_revision.removeprefix("sha256:"),
            verified.artifacts,
        )
    try:
        with _open_runtime_root(selected_home, create=False) as runtime_root:
            artifacts = _verify_stage_by_name(
                runtime_root=runtime_root,
                stage_name=normalized_revision.removeprefix("sha256:"),
                plugin_id=normalized_plugin_id,
                expected_revision=normalized_revision,
                expected_artifacts=None,
                missing_is_none=False,
            )
            if artifacts is None:
                raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.")
            _assert_runtime_root_identity(runtime_root)
            return _stage_result(
                runtime_root=runtime_root,
                plugin_id=normalized_plugin_id,
                revision=normalized_revision,
                artifacts=artifacts,
            )
    except RuntimeArtifactValidationError, PluginRuntimeArtifactError:
        raise
    except OSError as exc:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage verification failed closed."
        ) from exc


def snapshot_plugin_runtime_artifact_stage(
    *,
    app_home: Path,
    plugin_id: str,
    runtime_artifact_revision: str,
) -> PluginRuntimeArtifactSnapshot:
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_revision = validate_runtime_artifact_digest(runtime_artifact_revision)
    selected_home = _absolute_path(app_home)
    if sys.platform == "win32":
        from branespace.app.runtime.plugins.artifact_windows import snapshot

        try:
            captured = snapshot(
                app_home=selected_home, plugin_id=normalized_plugin_id, revision=normalized_revision
            )
        except OSError as exc:
            raise PluginRuntimeArtifactIntegrityError(
                "Windows runtime artifact snapshot failed closed."
            ) from exc
        return PluginRuntimeArtifactSnapshot(
            normalized_plugin_id,
            normalized_revision,
            selected_home
            / RUNTIME_ARTIFACT_DIRECTORY_NAME
            / normalized_revision.removeprefix("sha256:"),
            captured.artifacts,
            captured.contents,
        )
    try:
        with _open_runtime_root(selected_home, create=False) as runtime_root:
            inspected = _inspect_stage_by_name(
                runtime_root=runtime_root,
                stage_name=normalized_revision.removeprefix("sha256:"),
                plugin_id=normalized_plugin_id,
                expected_revision=normalized_revision,
                expected_artifacts=None,
                missing_is_none=False,
            )
            if inspected is None:
                raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.")
            _assert_runtime_root_identity(runtime_root)
            return PluginRuntimeArtifactSnapshot(
                plugin_id=normalized_plugin_id,
                runtime_artifact_revision=normalized_revision,
                root_path=runtime_root.root_path / normalized_revision.removeprefix("sha256:"),
                artifacts=inspected.artifacts,
                contents=inspected.contents,
            )
    except RuntimeArtifactValidationError, PluginRuntimeArtifactError:
        raise
    except OSError as exc:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage snapshot failed closed."
        ) from exc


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


def _stage_source_files(
    *,
    source_root: Path,
    artifact_paths: tuple[str, ...],
    stage_descriptor: int,
    created_directories: set[tuple[str, ...]],
) -> tuple[RuntimeArtifactFile, ...]:
    source_descriptor, source_fingerprint = _open_stable_directory(
        source_root,
        error_type=PluginRuntimeArtifactSourceError,
        message="runtime artifact source root must be a stable directory.",
    )
    artifacts: list[RuntimeArtifactFile] = []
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
            _write_stage_file(
                stage_descriptor=stage_descriptor,
                components=components,
                content=content,
                executable=executable,
                created_directories=created_directories,
            )
            artifacts.append(artifact)

        _assert_directory_path_stable(
            source_root,
            source_descriptor,
            source_fingerprint,
            error_type=PluginRuntimeArtifactSourceError,
            message="runtime artifact source root changed during staging.",
        )
    finally:
        os.close(source_descriptor)
    return normalize_runtime_artifact_files(artifacts)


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
    os.fchmod(stage_descriptor, _DIRECTORY_MODE)
    os.fsync(stage_descriptor)


def _verify_stage_by_name(
    *,
    runtime_root: _RuntimeRootHandle,
    stage_name: str,
    plugin_id: str,
    expected_revision: str,
    expected_artifacts: tuple[RuntimeArtifactFile, ...] | None,
    missing_is_none: bool,
) -> tuple[RuntimeArtifactFile, ...] | None:
    inspected = _inspect_stage_by_name(
        runtime_root=runtime_root,
        stage_name=stage_name,
        plugin_id=plugin_id,
        expected_revision=expected_revision,
        expected_artifacts=expected_artifacts,
        missing_is_none=missing_is_none,
    )
    return None if inspected is None else inspected.artifacts


def _inspect_stage_by_name(
    *,
    runtime_root: _RuntimeRootHandle,
    stage_name: str,
    plugin_id: str,
    expected_revision: str,
    expected_artifacts: tuple[RuntimeArtifactFile, ...] | None,
    missing_is_none: bool,
) -> _InspectedRuntimeArtifactStage | None:
    try:
        before = os.stat(stage_name, dir_fd=runtime_root.root_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        if missing_is_none:
            return None
        raise PluginRuntimeArtifactIntegrityError("runtime artifact stage is missing.") from None
    if not stat.S_ISDIR(before.st_mode):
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
        inspected = _inspect_stage_descriptor_snapshot(
            stage_descriptor=descriptor,
            plugin_id=plugin_id,
            expected_revision=expected_revision,
        )
        if expected_artifacts is not None and inspected.artifacts != expected_artifacts:
            raise PluginRuntimeArtifactIntegrityError(
                "existing runtime artifact stage does not match captured source."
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
        return inspected
    finally:
        os.close(descriptor)


def _inspect_stage_descriptor(
    *,
    stage_descriptor: int,
    plugin_id: str,
    expected_revision: str,
) -> tuple[RuntimeArtifactFile, ...]:
    return _inspect_stage_descriptor_snapshot(
        stage_descriptor=stage_descriptor,
        plugin_id=plugin_id,
        expected_revision=expected_revision,
    ).artifacts


def _inspect_stage_descriptor_snapshot(
    *,
    stage_descriptor: int,
    plugin_id: str,
    expected_revision: str,
) -> _InspectedRuntimeArtifactStage:
    state = _TreeScanState()
    artifacts: list[RuntimeArtifactFile] = []
    contents: list[tuple[str, bytes]] = []
    root_stat = os.fstat(stage_descriptor)
    if not stat.S_ISDIR(root_stat.st_mode) or stat.S_IMODE(root_stat.st_mode) != _DIRECTORY_MODE:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage root has invalid type or mode."
        )
    _scan_stage_directory(
        descriptor=stage_descriptor,
        prefix=(),
        state=state,
        artifacts=artifacts,
        contents=contents,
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
        contents=tuple(sorted(contents, key=lambda item: item[0])),
    )


def _scan_stage_directory(
    *,
    descriptor: int,
    prefix: tuple[str, ...],
    state: _TreeScanState,
    artifacts: list[RuntimeArtifactFile],
    contents: list[tuple[str, bytes]],
) -> int:
    before = os.fstat(descriptor)
    if not stat.S_ISDIR(before.st_mode) or stat.S_IMODE(before.st_mode) != _DIRECTORY_MODE:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage directory has invalid type or mode."
        )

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
            executable = stat.S_IMODE(file_stat.st_mode) == _STAGED_EXECUTABLE_MODE
            artifacts.append(
                RuntimeArtifactFile(
                    path=candidate_path,
                    executable=executable,
                    size_bytes=len(content),
                    content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
                )
            )
            contents.append((candidate_path, content))
            contained_files += 1

    after = os.fstat(descriptor)
    if _file_fingerprint(before) != _file_fingerprint(after):
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact stage directory changed during verification."
        )
    return contained_files


@contextmanager
def _open_runtime_root(app_home: Path, *, create: bool) -> Iterator[_RuntimeRootHandle]:
    home_descriptor, home_opened = _open_stable_directory(
        app_home,
        error_type=PluginRuntimeArtifactIntegrityError,
        message="Branespace home must be a stable directory.",
    )
    root_descriptor: int | None = None
    try:
        root_created = False
        if create:
            try:
                os.mkdir(
                    RUNTIME_ARTIFACT_DIRECTORY_NAME,
                    _RUNTIME_ROOT_MODE,
                    dir_fd=home_descriptor,
                )
                root_created = True
                os.fsync(home_descriptor)
            except FileExistsError:
                pass
        try:
            root_before = os.stat(
                RUNTIME_ARTIFACT_DIRECTORY_NAME,
                dir_fd=home_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            raise PluginRuntimeArtifactIntegrityError("runtime artifact root is missing.") from None
        if not stat.S_ISDIR(root_before.st_mode):
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact root must be a private stable directory."
            )
        root_descriptor = _open_directory_component(
            parent_descriptor=home_descriptor,
            name=RUNTIME_ARTIFACT_DIRECTORY_NAME,
            error_type=PluginRuntimeArtifactIntegrityError,
            message="runtime artifact root must be a private stable directory.",
        )
        root_opened = os.fstat(root_descriptor)
        if _file_fingerprint(root_before) != _file_fingerprint(root_opened):
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact root must be a private stable directory."
            )
        if root_created:
            os.fchmod(root_descriptor, _RUNTIME_ROOT_MODE)
            os.fsync(root_descriptor)
            root_opened = os.fstat(root_descriptor)
        if stat.S_IMODE(root_opened.st_mode) != _RUNTIME_ROOT_MODE:
            raise PluginRuntimeArtifactIntegrityError("runtime artifact root must be private.")
        yield _RuntimeRootHandle(
            app_home=app_home,
            app_home_descriptor=home_descriptor,
            app_home_identity=_file_identity(home_opened),
            root_path=app_home / RUNTIME_ARTIFACT_DIRECTORY_NAME,
            root_descriptor=root_descriptor,
            root_identity=_file_identity(root_opened),
        )
    finally:
        if root_descriptor is not None:
            os.close(root_descriptor)
        os.close(home_descriptor)


def _assert_runtime_root_identity(runtime_root: _RuntimeRootHandle) -> None:
    try:
        home_path = os.stat(runtime_root.app_home, follow_symlinks=False)
        home_descriptor = os.fstat(runtime_root.app_home_descriptor)
        root_path = os.stat(
            RUNTIME_ARTIFACT_DIRECTORY_NAME,
            dir_fd=runtime_root.app_home_descriptor,
            follow_symlinks=False,
        )
        root_descriptor = os.fstat(runtime_root.root_descriptor)
    except OSError as exc:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact root changed during the operation."
        ) from exc
    if (
        _file_identity(home_path) != runtime_root.app_home_identity
        or _file_identity(home_descriptor) != runtime_root.app_home_identity
        or _file_identity(root_path) != runtime_root.root_identity
        or _file_identity(root_descriptor) != runtime_root.root_identity
        or stat.S_IMODE(root_descriptor.st_mode) != _RUNTIME_ROOT_MODE
    ):
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact root changed during the operation."
        )


def _create_temporary_stage(runtime_root_descriptor: int) -> tuple[str, int]:
    for _ in range(128):
        name = ".tmp-" + secrets.token_hex(16)
        try:
            os.mkdir(name, _STAGING_DIRECTORY_MODE, dir_fd=runtime_root_descriptor)
        except FileExistsError:
            continue
        try:
            before = os.stat(name, dir_fd=runtime_root_descriptor, follow_symlinks=False)
            descriptor = _open_directory_component(
                parent_descriptor=runtime_root_descriptor,
                name=name,
                error_type=PluginRuntimeArtifactIntegrityError,
                message="private temporary runtime artifact stage could not be opened.",
            )
        except OSError, PluginRuntimeArtifactError:
            _discard_tree_safely(runtime_root_descriptor, name)
            raise
        try:
            opened = os.fstat(descriptor)
        except OSError as exc:
            os.close(descriptor)
            _discard_tree_safely(runtime_root_descriptor, name)
            raise PluginRuntimeArtifactIntegrityError(
                "private temporary runtime artifact stage could not be verified."
            ) from exc
        if (
            _file_fingerprint(before) != _file_fingerprint(opened)
            or stat.S_IMODE(opened.st_mode) != _STAGING_DIRECTORY_MODE
        ):
            os.close(descriptor)
            _discard_tree_safely(runtime_root_descriptor, name)
            raise PluginRuntimeArtifactIntegrityError(
                "private temporary runtime artifact stage has invalid mode."
            )
        return name, descriptor
    raise PluginRuntimeArtifactIntegrityError(
        "private temporary runtime artifact stage could not be allocated."
    )


def _rename_directory_no_replace(
    *,
    parent_descriptor: int,
    source_name: str,
    destination_name: str,
) -> bool:
    library = ctypes.CDLL(None, use_errno=True)
    source_bytes = os.fsencode(source_name)
    destination_bytes = os.fsencode(destination_name)
    if sys.platform == "darwin":
        function = getattr(library, "renameatx_np", None)
        flag = 0x00000004  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        function = getattr(library, "renameat2", None)
        flag = 0x00000001  # RENAME_NOREPLACE
    else:
        function = None
        flag = 0
    if function is None:
        raise PluginRuntimeArtifactIntegrityError(
            "atomic no-replace runtime artifact publication is unavailable."
        )
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    result = function(
        parent_descriptor,
        source_bytes,
        parent_descriptor,
        destination_bytes,
        flag,
    )
    if result == 0:
        return True
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        return False
    raise PluginRuntimeArtifactIntegrityError(
        "atomic runtime artifact publication failed closed."
    ) from OSError(error_number, os.strerror(error_number))


def _discard_tree_safely(parent_descriptor: int, name: str) -> None:
    try:
        descriptor = _open_directory_component(
            parent_descriptor=parent_descriptor,
            name=name,
            error_type=PluginRuntimeArtifactIntegrityError,
            message="temporary stage cleanup failed.",
        )
    except PluginRuntimeArtifactIntegrityError:
        return
    try:
        os.fchmod(descriptor, _STAGING_DIRECTORY_MODE)
        with os.scandir(descriptor) as entries:
            for entry in entries:
                try:
                    entry_stat = os.stat(entry.name, dir_fd=descriptor, follow_symlinks=False)
                    if stat.S_ISDIR(entry_stat.st_mode):
                        _discard_tree_safely(descriptor, entry.name)
                    else:
                        os.unlink(entry.name, dir_fd=descriptor)
                except OSError:
                    continue
    finally:
        os.close(descriptor)
    with suppress(OSError):
        os.rmdir(name, dir_fd=parent_descriptor)


def _write_all(descriptor: int, content: bytes) -> None:
    view = memoryview(content)
    written = 0
    while written < len(view):
        count = os.write(descriptor, view[written:])
        if count <= 0:
            raise PluginRuntimeArtifactIntegrityError(
                "temporary runtime artifact file could not be written."
            )
        written += count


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
