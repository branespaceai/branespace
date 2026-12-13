from __future__ import annotations

import ctypes
import errno
import os
import re
import secrets
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

RUNTIME_ARTIFACT_DIRECTORY_NAME = "runtime_artifacts"
_RUNTIME_ROOT_MODE = 0o700
_STAGED_FILE_MODE = 0o400
_STAGED_EXECUTABLE_MODE = 0o500
_STAGING_DIRECTORY_MODE = 0o700
_READ_CHUNK_BYTES = 1_048_576
_DARWIN_SCRATCH_PREFIX = ".tmp-d1-"
_DARWIN_SCRATCH_PATTERN = re.compile(r"\.tmp-d1-[0-9a-f]{32}\Z")
_SCRATCH_STAGE_PATTERN = re.compile(r"\.tmp(?:-d1)?-[0-9a-f]{32}\Z")


@dataclass(frozen=True, slots=True)
class _RuntimeRootHandle:
    app_home: Path
    app_home_descriptor: int
    app_home_identity: tuple[int, int]
    root_path: Path
    root_descriptor: int
    root_identity: tuple[int, int]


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
            with suppress(OSError):
                os.close(descriptor)


def _directory_open_flags() -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"):
        flags |= _required_open_flag(name)
    return flags


def _open_directory_component(
    *,
    parent_descriptor: int,
    name: str,
    error_type: type[PluginRuntimeArtifactError],
    message: str,
) -> int:
    try:
        descriptor = os.open(name, _directory_open_flags(), dir_fd=parent_descriptor)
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
    stable_fingerprint: bool = True,
    require_current_uid: bool = False,
) -> tuple[int, os.stat_result]:
    current_uid = os.geteuid() if require_current_uid else -1
    try:
        before = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise error_type(message) from exc
    if not stat.S_ISDIR(before.st_mode) or (require_current_uid and before.st_uid != current_uid):
        raise error_type(message)
    try:
        descriptor = os.open(path, _directory_open_flags())
    except OSError as exc:
        raise error_type(message) from exc
    try:
        opened = os.fstat(descriptor)
    except OSError as exc:
        os.close(descriptor)
        raise error_type(message) from exc
    same = (
        _file_fingerprint(before) == _file_fingerprint(opened)
        if stable_fingerprint
        else _file_identity(before) == _file_identity(opened)
    )
    if (
        not stat.S_ISDIR(opened.st_mode)
        or not same
        or (require_current_uid and opened.st_uid != current_uid)
    ):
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


def _acquire_runtime_root_lock(descriptor: int, *, exclusive: bool) -> None:
    if sys.platform != "darwin":
        return
    import fcntl

    operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    try:
        fcntl.flock(descriptor, operation)
    except OSError as exc:
        raise PluginRuntimeArtifactError(
            "runtime artifact root locking is unavailable on this filesystem."
        ) from exc


@contextmanager
def _open_runtime_root(
    app_home: Path,
    *,
    create: bool,
    exclusive: bool,
) -> Iterator[_RuntimeRootHandle]:
    current_uid = os.geteuid()
    home_descriptor, home_opened = _open_stable_directory(
        app_home,
        error_type=PluginRuntimeArtifactIntegrityError,
        message="Branespace home must be a stable directory.",
        stable_fingerprint=False,
        require_current_uid=True,
    )
    root_descriptor: int | None = None
    try:
        root_created = False
        if create:
            with suppress(FileExistsError):
                os.mkdir(
                    RUNTIME_ARTIFACT_DIRECTORY_NAME, _RUNTIME_ROOT_MODE, dir_fd=home_descriptor
                )
                root_created = True
                os.fsync(home_descriptor)
        try:
            root_before = os.stat(
                RUNTIME_ARTIFACT_DIRECTORY_NAME, dir_fd=home_descriptor, follow_symlinks=False
            )
        except FileNotFoundError:
            raise PluginRuntimeArtifactIntegrityError("runtime artifact root is missing.") from None
        if not stat.S_ISDIR(root_before.st_mode) or root_before.st_uid != current_uid:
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
        if root_opened.st_uid != current_uid or _file_identity(root_before) != _file_identity(
            root_opened
        ):
            raise PluginRuntimeArtifactIntegrityError(
                "runtime artifact root must be a private stable directory."
            )
        if not root_created and stat.S_IMODE(root_opened.st_mode) != _RUNTIME_ROOT_MODE:
            raise PluginRuntimeArtifactIntegrityError("runtime artifact root must be private.")
        _acquire_runtime_root_lock(root_descriptor, exclusive=exclusive)
        if root_created:
            os.fchmod(root_descriptor, _RUNTIME_ROOT_MODE)
            os.fsync(root_descriptor)
            root_opened = os.fstat(root_descriptor)
        if stat.S_IMODE(root_opened.st_mode) != _RUNTIME_ROOT_MODE:
            raise PluginRuntimeArtifactIntegrityError("runtime artifact root must be private.")
        handle = _RuntimeRootHandle(
            app_home,
            home_descriptor,
            _file_identity(home_opened),
            app_home / RUNTIME_ARTIFACT_DIRECTORY_NAME,
            root_descriptor,
            _file_identity(root_opened),
        )
        _assert_runtime_root_identity(handle)
        yield handle
    finally:
        try:
            if root_descriptor is not None:
                os.close(root_descriptor)
        finally:
            os.close(home_descriptor)


def _assert_runtime_root_identity(runtime_root: _RuntimeRootHandle) -> None:
    uid = os.geteuid()
    try:
        stats = (
            (os.stat(runtime_root.app_home, follow_symlinks=False), runtime_root.app_home_identity),
            (os.fstat(runtime_root.app_home_descriptor), runtime_root.app_home_identity),
            (
                os.stat(
                    RUNTIME_ARTIFACT_DIRECTORY_NAME,
                    dir_fd=runtime_root.app_home_descriptor,
                    follow_symlinks=False,
                ),
                runtime_root.root_identity,
            ),
            (os.fstat(runtime_root.root_descriptor), runtime_root.root_identity),
        )
    except OSError as exc:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact root changed during the operation."
        ) from exc
    if (
        any(st.st_uid != uid or _file_identity(st) != ident for st, ident in stats)
        or stat.S_IMODE(stats[-1][0].st_mode) != _RUNTIME_ROOT_MODE
    ):
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact root changed during the operation."
        )


def _canonical_owned_directory(
    path: Path, *, error_type: type[PluginRuntimeArtifactError], message: str
) -> Path:
    fd, opened = _open_stable_directory(
        Path(path).expanduser().absolute(),
        error_type=error_type,
        message=message,
        stable_fingerprint=False,
        require_current_uid=True,
    )
    os.close(fd)
    try:
        resolved = Path(path).expanduser().resolve(strict=True)
        if _file_identity(os.stat(resolved, follow_symlinks=False)) == _file_identity(opened):
            return resolved
    except OSError, RuntimeError:
        pass
    raise error_type(message)


@contextmanager
def _enter_live_runtime_maintenance(
    app_home: Path, custody: StorageMaintenanceCustody | None
) -> Iterator[tuple[Path, StorageMaintenanceCustody]]:
    selected_home = _canonical_owned_directory(
        app_home,
        error_type=PluginRuntimeArtifactIntegrityError,
        message="Branespace home must be a stable directory.",
    )
    if custody is None:
        with personal_storage_maintenance(selected_home, require_existing=True) as active:
            require_storage_maintenance(active, selected_home)
            yield selected_home, active
        return
    if type(custody) is not StorageMaintenanceCustody:
        raise CoreStorageUnavailable("Core maintenance custody is unavailable.")
    require_storage_maintenance(custody, custody._home)
    if custody._home.resolve() != selected_home:
        raise CoreStorageUnavailable("Core maintenance custody does not match target home.")
    yield selected_home, custody


def _assert_runtime_root_bound_to_maintenance(
    runtime_root: _RuntimeRootHandle, active_custody: StorageMaintenanceCustody
) -> None:
    _assert_runtime_root_identity(runtime_root)
    require_storage_maintenance(active_custody, active_custody._home)
    try:
        cfg = os.stat("config", dir_fd=runtime_root.app_home_descriptor, follow_symlinks=False)
        expected = (
            os.fstat(active_custody._native[0])
            if active_custody._native is not None
            else (active_custody._home / "config").lstat()
        )
        if _file_identity(cfg) == _file_identity(expected):
            return
    except OSError:
        pass
    raise CoreStorageUnavailable("Core runtime custody directory changed.")


def _create_temporary_stage(runtime_root_descriptor: int) -> tuple[str, int, tuple[int, int]]:
    prefix = _DARWIN_SCRATCH_PREFIX if sys.platform == "darwin" else ".tmp-"
    for _ in range(128):
        name = prefix + secrets.token_hex(16)
        try:
            os.mkdir(name, _STAGING_DIRECTORY_MODE, dir_fd=runtime_root_descriptor)
        except FileExistsError:
            continue
        created_identity: tuple[int, int] | None = None
        descriptor: int | None = None
        try:
            before = os.stat(name, dir_fd=runtime_root_descriptor, follow_symlinks=False)
            created_identity = _file_identity(before)
            descriptor = _open_directory_component(
                parent_descriptor=runtime_root_descriptor,
                name=name,
                error_type=PluginRuntimeArtifactIntegrityError,
                message="private temporary runtime artifact stage could not be opened.",
            )
            opened = os.fstat(descriptor)
            if (
                _file_fingerprint(before) != _file_fingerprint(opened)
                or stat.S_IMODE(opened.st_mode) != _STAGING_DIRECTORY_MODE
            ):
                raise PluginRuntimeArtifactIntegrityError(
                    "private temporary runtime artifact stage has invalid mode."
                )
            return name, descriptor, _file_identity(opened)
        except BaseException as exc:
            if descriptor is not None:
                with suppress(OSError):
                    os.close(descriptor)
            _discard_scratch_stage(
                runtime_root_descriptor,
                name,
                expected_identity=created_identity,
                suppress_errors=True,
            )
            if isinstance(exc, OSError) and not isinstance(exc, PluginRuntimeArtifactError):
                raise PluginRuntimeArtifactIntegrityError(
                    "private temporary runtime artifact stage could not be verified."
                ) from exc
            raise
    raise PluginRuntimeArtifactIntegrityError(
        "private temporary runtime artifact stage could not be allocated."
    )


def rename_directory_no_replace(
    *,
    parent_descriptor: int,
    source_name: str,
    destination_name: str,
    error_type: type[Exception],
    unavailable_message: str,
    failed_message: str,
) -> bool:
    if os.name != "posix":
        raise error_type(unavailable_message)
    library = ctypes.CDLL(None, use_errno=True)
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
        raise error_type(unavailable_message)
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    ctypes.set_errno(0)
    result = function(
        parent_descriptor,
        os.fsencode(source_name),
        parent_descriptor,
        os.fsencode(destination_name),
        flag,
    )
    if result == 0:
        return True
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        return False
    raise error_type(failed_message) from OSError(error_number, os.strerror(error_number))


def _require_owned_dir_stat(
    st: os.stat_result,
    *,
    expected_dev: int,
    current_uid: int,
    expected_identity: tuple[int, int] | None = None,
) -> None:
    if expected_identity is not None and _file_identity(st) != expected_identity:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact scratch identity changed during cleanup."
        )
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != current_uid or st.st_dev != expected_dev:
        raise PluginRuntimeArtifactIntegrityError(
            "runtime artifact scratch entry has invalid custody."
        )


def _remove_owned_scratch_subtree(
    parent_fd: int,
    name: str,
    *,
    expected_dev: int,
    current_uid: int,
    expected_identity: tuple[int, int] | None,
) -> None:
    try:
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    _require_owned_dir_stat(
        before,
        expected_dev=expected_dev,
        current_uid=current_uid,
        expected_identity=expected_identity,
    )
    fd = _open_directory_component(
        parent_descriptor=parent_fd,
        name=name,
        error_type=PluginRuntimeArtifactIntegrityError,
        message="temporary stage cleanup failed.",
    )
    try:
        _require_owned_dir_stat(
            os.fstat(fd),
            expected_dev=expected_dev,
            current_uid=current_uid,
            expected_identity=_file_identity(before),
        )
        os.fchmod(fd, _STAGING_DIRECTORY_MODE)
        with os.scandir(fd) as entries:
            for entry in entries:
                est = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                if est.st_uid != current_uid or est.st_dev != expected_dev:
                    raise PluginRuntimeArtifactIntegrityError(
                        "runtime artifact scratch child has invalid custody."
                    )
                if stat.S_ISDIR(est.st_mode):
                    _remove_owned_scratch_subtree(
                        fd,
                        entry.name,
                        expected_dev=expected_dev,
                        current_uid=current_uid,
                        expected_identity=_file_identity(est),
                    )
                else:
                    os.unlink(entry.name, dir_fd=fd)
    finally:
        os.close(fd)
    os.rmdir(name, dir_fd=parent_fd)


def _discard_scratch_stage(
    root_descriptor: int,
    name: str,
    *,
    expected_identity: tuple[int, int] | None = None,
    suppress_errors: bool = False,
) -> None:
    if _SCRATCH_STAGE_PATTERN.fullmatch(name) is None:
        if suppress_errors:
            return
        raise PluginRuntimeArtifactIntegrityError(
            "refusing to remove a non-scratch runtime artifact directory."
        )
    try:
        _remove_owned_scratch_subtree(
            root_descriptor,
            name,
            expected_dev=os.fstat(root_descriptor).st_dev,
            current_uid=os.geteuid(),
            expected_identity=expected_identity,
        )
    except PluginRuntimeArtifactError:
        if not suppress_errors:
            raise
    except OSError as exc:
        if not suppress_errors:
            raise PluginRuntimeArtifactError(
                f"runtime artifact scratch cleanup encountered an I/O error on {name}; inspect runtime_artifacts."
            ) from exc


def _sweep_owned_darwin_scratch(root_descriptor: int) -> tuple[str, ...]:
    if sys.platform != "darwin":
        return ()
    expected_dev, current_uid = os.fstat(root_descriptor).st_dev, os.geteuid()
    with os.scandir(root_descriptor) as entries:
        names = sorted(e.name for e in entries if _DARWIN_SCRATCH_PATTERN.fullmatch(e.name))
    verified: list[tuple[str, tuple[int, int]]] = []
    for name in names:
        try:
            before = os.stat(name, dir_fd=root_descriptor, follow_symlinks=False)
        except FileNotFoundError:
            continue
        _require_owned_dir_stat(before, expected_dev=expected_dev, current_uid=current_uid)
        verified.append((name, _file_identity(before)))
    if not verified:
        return ()
    for name, ident in verified:
        _discard_scratch_stage(root_descriptor, name, expected_identity=ident)
    try:
        os.fsync(root_descriptor)
    except OSError as exc:
        raise PluginRuntimeArtifactError(
            "runtime artifact scratch entries were removed but parent durability failed; verify runtime_artifacts."
        ) from exc
    return tuple(name for name, _ in verified)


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
