from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
)

_STAGED_FILE_MODE = 0o400
_STAGED_EXECUTABLE_MODE = 0o500
_READ_CHUNK_BYTES = 1_048_576


class PluginRuntimeArtifactError(RuntimeError):
    """Base error for stable runtime artifact staging and resolution."""


class PluginRuntimeArtifactSourceError(PluginRuntimeArtifactError):
    """Raised when declared mutable source cannot be captured stably."""


class PluginRuntimeArtifactIntegrityError(PluginRuntimeArtifactError):
    """Raised when a content-addressed stage is absent, malformed, or modified."""


def _read_stable_regular_file(
    *,
    parent_descriptor: int,
    name: str,
    error_type: type[PluginRuntimeArtifactError],
    message: str,
    require_stage_mode: bool,
    maximum_operation_bytes: int = MAX_RUNTIME_ARTIFACT_FILE_BYTES,
    operation_limit_message: str | None = None,
) -> tuple[bytes, os.stat_result]:
    try:
        before = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise error_type(message) from exc
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise error_type(message)
    if before.st_size > MAX_RUNTIME_ARTIFACT_FILE_BYTES:
        raise error_type(f"runtime artifact file exceeds {MAX_RUNTIME_ARTIFACT_FILE_BYTES} bytes.")
    if before.st_size > maximum_operation_bytes:
        raise error_type(
            operation_limit_message or "runtime artifact operation byte limit exceeded."
        )
    if require_stage_mode and stat.S_IMODE(before.st_mode) not in {
        _STAGED_FILE_MODE,
        _STAGED_EXECUTABLE_MODE,
    }:
        raise error_type("runtime artifact stage file has invalid mode.")

    flags = os.O_RDONLY
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_NONBLOCK")
    flags |= _required_open_flag("O_NOFOLLOW")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise error_type(message) from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or _file_fingerprint(before) != _file_fingerprint(opened)
        ):
            raise error_type(message)
        read_limit = min(MAX_RUNTIME_ARTIFACT_FILE_BYTES, maximum_operation_bytes)
        read_limit_message = (
            f"runtime artifact file exceeds {MAX_RUNTIME_ARTIFACT_FILE_BYTES} bytes."
            if maximum_operation_bytes >= MAX_RUNTIME_ARTIFACT_FILE_BYTES
            else operation_limit_message
        )
        content = _read_bounded_file(
            descriptor,
            error_type=error_type,
            maximum_bytes=read_limit,
            operation_limit_message=read_limit_message,
        )
        after_descriptor = os.fstat(descriptor)
        try:
            after_path = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
        except OSError as exc:
            raise error_type(message) from exc
        if (
            _file_fingerprint(opened) != _file_fingerprint(after_descriptor)
            or _file_fingerprint(opened) != _file_fingerprint(after_path)
            or len(content) != opened.st_size
        ):
            raise error_type(message)
        return content, opened
    finally:
        os.close(descriptor)


def _read_bounded_file(
    descriptor: int,
    *,
    error_type: type[PluginRuntimeArtifactError],
    maximum_bytes: int,
    operation_limit_message: str | None,
) -> bytes:
    content = bytearray()
    while len(content) <= maximum_bytes:
        remaining = maximum_bytes + 1 - len(content)
        chunk = os.read(descriptor, min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        content.extend(chunk)
    if len(content) > maximum_bytes:
        raise error_type(
            operation_limit_message or "runtime artifact operation byte limit exceeded."
        )
    return bytes(content)


@contextmanager
def _open_directory_chain(
    *,
    root_descriptor: int,
    components: tuple[str, ...],
    error_type: type[PluginRuntimeArtifactError],
    message: str,
    verify_after: bool = True,
) -> Iterator[int]:
    descriptors = [os.dup(root_descriptor)]
    opened_links: list[tuple[str, os.stat_result]] = []
    try:
        for component in components:
            parent_descriptor = descriptors[-1]
            try:
                before = os.stat(
                    component,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
            except OSError as exc:
                raise error_type(message) from exc
            if not stat.S_ISDIR(before.st_mode):
                raise error_type(message)
            child_descriptor = _open_directory_component(
                parent_descriptor=parent_descriptor,
                name=component,
                error_type=error_type,
                message=message,
            )
            try:
                opened = os.fstat(child_descriptor)
            except OSError as exc:
                os.close(child_descriptor)
                raise error_type(message) from exc
            if _file_fingerprint(before) != _file_fingerprint(opened):
                os.close(child_descriptor)
                raise error_type(message)
            descriptors.append(child_descriptor)
            opened_links.append((component, opened))
        yield descriptors[-1]
        for index, (component, opened) in enumerate(opened_links if verify_after else ()):
            parent_descriptor = descriptors[index]
            child_descriptor = descriptors[index + 1]
            after_descriptor = os.fstat(child_descriptor)
            try:
                after_path = os.stat(
                    component,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
            except OSError as exc:
                raise error_type(message) from exc
            if _file_fingerprint(opened) != _file_fingerprint(
                after_descriptor
            ) or _file_fingerprint(opened) != _file_fingerprint(after_path):
                raise error_type(message)
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _open_directory_component(
    *,
    parent_descriptor: int,
    name: str,
    error_type: type[PluginRuntimeArtifactError],
    message: str,
) -> int:
    flags = os.O_RDONLY
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    flags |= _required_open_flag("O_NONBLOCK")
    try:
        descriptor = os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        raise error_type(message) from exc
    try:
        opened = os.fstat(descriptor)
    except OSError as exc:
        os.close(descriptor)
        raise error_type(message) from exc
    if not stat.S_ISDIR(opened.st_mode):
        os.close(descriptor)
        raise error_type(message)
    return descriptor


def _open_stable_directory(
    path: Path,
    *,
    error_type: type[PluginRuntimeArtifactError],
    message: str,
) -> tuple[int, os.stat_result]:
    try:
        before = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise error_type(message) from exc
    if not stat.S_ISDIR(before.st_mode):
        raise error_type(message)

    flags = os.O_RDONLY
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= _required_open_flag("O_DIRECTORY")
    flags |= _required_open_flag("O_NOFOLLOW")
    flags |= _required_open_flag("O_NONBLOCK")
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise error_type(message) from exc
    try:
        opened = os.fstat(descriptor)
    except OSError as exc:
        os.close(descriptor)
        raise error_type(message) from exc
    if not stat.S_ISDIR(opened.st_mode) or _file_fingerprint(before) != _file_fingerprint(opened):
        os.close(descriptor)
        raise error_type(message)
    return descriptor, opened


def _assert_directory_path_stable(
    path: Path,
    descriptor: int,
    opened: os.stat_result,
    *,
    error_type: type[PluginRuntimeArtifactError],
    message: str,
) -> None:
    after_descriptor = os.fstat(descriptor)
    try:
        after_path = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise error_type(message) from exc
    if _file_fingerprint(opened) != _file_fingerprint(after_descriptor) or _file_fingerprint(
        opened
    ) != _file_fingerprint(after_path):
        raise error_type(message)


def _required_open_flag(name: str) -> int:
    flag = getattr(os, name, None)
    if type(flag) is not int or flag == 0:
        raise PluginRuntimeArtifactError(
            f"required runtime artifact filesystem flag is unavailable: {name}."
        )
    return flag


def _file_identity(value: os.stat_result) -> tuple[int, int]:
    return (value.st_dev, value.st_ino)


def _file_fingerprint(value: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )
