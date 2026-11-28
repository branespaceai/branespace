"""Local Memory generation exclusion without a database connection.

Persistent private files carry only a versioned, hashed lock identity. Native
shared/exclusive locks preserve provider-before-scope ordering and release on
process death. Corpus data, generation CAS and authority remain in the selected
storage adapter. One running code generation per home is required.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import time
from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON = (
    "Memory active-generation cross-process fence unavailable."
)
_FENCE_ROOT = ("runs", "coordination", "memory-active-generation-v2")
_DIGEST_DOMAIN = "branespace.memory.active_generation.cross_process_fence.v2"
_LOCK_TIMEOUT_MS = 60_000
_IDENTITY_LIMIT = 256
_PROVIDER_SHARED_SCOPE_SHARED = "provider_shared_scope_shared"
_PROVIDER_SHARED_SCOPE_EXCLUSIVE = "provider_shared_scope_exclusive"
_PROVIDER_EXCLUSIVE = "provider_exclusive"


class MemoryActiveGenerationFenceUnavailable(RuntimeError):
    """Fixed host-facing failure for unavailable cross-process custody."""


class _FenceBusy(Exception):
    """Internal sentinel when a non-blocking lock attempt sees a live owner."""


class _FileFenceHandle:
    __slots__ = ("path", "descriptor", "identity", "native_custody", "locked")

    def __init__(self, path, *, descriptor, identity, native_custody=None):
        self.path, self.descriptor, self.identity = path, descriptor, identity
        self.native_custody = native_custody
        self.locked = False

    def require_active(self):
        if self.descriptor is None or not self.locked:
            raise _unavailable()
        if self.native_custody is not None:
            self.native_custody.require_active()
        elif (
            _regular_file_identity(self.path) != self.identity
            or _descriptor_identity(self.descriptor) != self.identity
        ):
            raise _unavailable()

    def release(self):
        descriptor, self.descriptor = self.descriptor, None
        self.locked = False
        if self.native_custody is not None:
            self.native_custody.release()
        elif descriptor is not None:
            # Closing this open-file description releases only its own lock.
            os.close(descriptor)


class MemoryActiveGenerationFenceCustody:
    """Owner-thread-affine use with same-process, cross-thread-safe release."""

    __slots__ = (
        "_handles",
        "_lock",
        "_mode",
        "_owner_pid",
        "_owner_thread_id",
        "_released",
    )

    def __init__(
        self,
        *,
        mode: str,
        handles: tuple[_FileFenceHandle, ...],
    ) -> None:
        if (
            mode
            not in {
                _PROVIDER_SHARED_SCOPE_SHARED,
                _PROVIDER_SHARED_SCOPE_EXCLUSIVE,
                _PROVIDER_EXCLUSIVE,
            }
            or type(handles) is not tuple
            or not handles
            or any(type(handle) is not _FileFenceHandle for handle in handles)
        ):
            raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)
        self._mode = mode
        self._handles = handles
        self._owner_pid = os.getpid()
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._released = False
        self._require_active()

    def _require_active(self) -> None:
        failed = False
        with self._lock:
            if (
                self._released
                or os.getpid() != self._owner_pid
                or get_ident() != self._owner_thread_id
            ):
                failed = True
            else:
                try:
                    for handle in self._handles:
                        handle.require_active()
                except BaseException:
                    failed = True
        if failed:
            raise _unavailable()

    def release(self) -> None:
        """Release every held file lock in reverse acquisition order."""

        with self._lock:
            if self._released:
                return
            if os.getpid() != self._owner_pid:
                raise _unavailable()
            self._released = True
            handles = self._handles
        failed = False
        for handle in reversed(handles):
            try:
                handle.release()
            except BaseException:
                failed = True
        if failed:
            raise _unavailable() from None

    def _release_for_sequential_response_construction_cleanup(self) -> None:
        """Retry each unresolved handle during response-construction cleanup."""

        with self._lock:
            if self._released:
                return
            if os.getpid() != self._owner_pid:
                raise _unavailable()
            remaining: list[_FileFenceHandle] = []
            for handle in reversed(self._handles):
                try:
                    handle.release()
                except BaseException:
                    remaining.append(handle)
            self._handles = tuple(reversed(remaining))
            self._released = not self._handles
        if remaining:
            raise _unavailable() from None

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory active-generation cross-process fence custody>"


def acquire_memory_active_generation_shared_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> MemoryActiveGenerationFenceCustody:
    """Hold provider-shared plus scope-shared custody for a pin owner."""

    return _acquire_hierarchical_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
        mode=_PROVIDER_SHARED_SCOPE_SHARED,
    )


def try_acquire_memory_active_generation_shared_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> MemoryActiveGenerationFenceCustody | None:
    """Non-blocking shared scope custody probe; returns None when an exclusive owner is live."""

    try:
        return _acquire_hierarchical_fence(
            app_home=app_home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
            mode=_PROVIDER_SHARED_SCOPE_SHARED,
            non_blocking=True,
        )
    except _FenceBusy:
        return None


def acquire_memory_active_generation_exclusive_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> MemoryActiveGenerationFenceCustody:
    """Hold provider-shared plus scope-exclusive custody for opaque writes."""

    return _acquire_hierarchical_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
        mode=_PROVIDER_SHARED_SCOPE_EXCLUSIVE,
    )


def acquire_memory_active_generation_exclusive_provider_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
) -> MemoryActiveGenerationFenceCustody:
    """Hold provider-wide exclusive custody while migrations may rewrite scopes."""

    handles: list[_FileFenceHandle] = []
    try:
        home = _require_home(app_home)
        root = _fence_root(home)
        provider_digest = _fence_digest(
            kind="provider",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=None,
        )
        handles.append(
            _acquire_file_fence(
                root / f"provider-{provider_digest}.lock",
                exclusive=True,
                fence_kind="provider",
                key_digest=provider_digest,
            )
        )
        return MemoryActiveGenerationFenceCustody(
            mode=_PROVIDER_EXCLUSIVE,
            handles=tuple(handles),
        )
    except BaseException:
        _release_handles_no_raise(handles)
    raise _unavailable()


def _acquire_hierarchical_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
    mode: str,
    non_blocking: bool = False,
) -> MemoryActiveGenerationFenceCustody:
    handles: list[_FileFenceHandle] = []
    try:
        home = _require_home(app_home)
        root = _fence_root(home)
        provider_digest = _fence_digest(
            kind="provider",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=None,
        )
        scope_digest = _fence_digest(
            kind="scope",
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
        # Provider-before-scope is the one global lock order.  It lets
        # migrations exclude every scope without making unrelated scopes
        # serialize their ordinary provider-private operations.
        handles.append(
            _acquire_file_fence(
                root / f"provider-{provider_digest}.lock",
                exclusive=False,
                fence_kind="provider",
                key_digest=provider_digest,
                non_blocking=non_blocking,
            )
        )
        handles.append(
            _acquire_file_fence(
                root / f"scope-{scope_digest}.lock",
                exclusive=mode == _PROVIDER_SHARED_SCOPE_EXCLUSIVE,
                fence_kind="scope",
                key_digest=scope_digest,
                non_blocking=non_blocking,
            )
        )
        return MemoryActiveGenerationFenceCustody(
            mode=mode,
            handles=tuple(handles),
        )
    except _FenceBusy:
        _release_handles_no_raise(handles)
        raise
    except BaseException:
        _release_handles_no_raise(handles)
    raise _unavailable()


def _acquire_file_fence(path, *, exclusive, fence_kind, key_digest, non_blocking=False):
    handle = None
    try:
        if os.name == "nt":
            from .windows_coordination import WindowsMemoryFenceFile

            native = WindowsMemoryFenceFile(path)
            handle = _FileFenceHandle(
                path, descriptor=native.descriptor, identity=None, native_custody=native
            )
        elif os.name == "posix":
            descriptor, identity = _open_persistent_lock_file(path)
            handle = _FileFenceHandle(path, descriptor=descriptor, identity=identity)
        else:
            raise OSError("Memory file locking is unavailable on this platform")
        deadline = time.monotonic() + _LOCK_TIMEOUT_MS / 1000
        _lock_file(handle, exclusive=exclusive, deadline=deadline, non_blocking=non_blocking)
        expected = _identity_bytes(fence_kind, key_digest)
        content = _read_identity(handle)
        if not content:
            if not exclusive:
                # Never upgrade a shared lock: concurrent first readers must
                # all be able to yield to the one initializing writer.
                _unlock_file(handle)
                _lock_file(handle, exclusive=True, deadline=deadline, non_blocking=non_blocking)
            _initialize_empty_identity(handle, expected=expected)
            if not exclusive:
                _unlock_file(handle)
                _lock_file(handle, exclusive=False, deadline=deadline, non_blocking=non_blocking)
            content = _read_identity(handle)
        _validate_identity(handle, expected=expected, content=content)
        handle.require_active()
        return handle
    except BaseException:
        if handle is not None:
            with suppress(BaseException):
                handle.release()
        raise


def _lock_file(handle, *, exclusive, deadline, non_blocking=False):
    while True:
        if handle.native_custody is not None:
            acquired = handle.native_custody.try_lock(exclusive=exclusive)
        else:
            import fcntl

            try:
                fcntl.flock(
                    handle.descriptor,
                    (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB,
                )
                acquired = True
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN}:
                    raise
                acquired = False
        if acquired:
            handle.locked = True
            return
        if non_blocking:
            raise _FenceBusy
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Memory coordination lock wait expired")
        time.sleep(min(0.01, remaining))


def _unlock_file(handle):
    if handle.native_custody is not None:
        handle.native_custody.unlock()
    else:
        import fcntl

        fcntl.flock(handle.descriptor, fcntl.LOCK_UN)
    handle.locked = False


def _identity_bytes(fence_kind, key_digest):
    if (
        fence_kind not in {"provider", "scope"}
        or type(key_digest) is not str
        or len(key_digest) != 64
        or any(c not in "0123456789abcdef" for c in key_digest)
    ):
        raise ValueError("Memory coordination key is invalid")
    return f"{_DIGEST_DOMAIN}\n{fence_kind}\n{key_digest}\n".encode("ascii")


def _read_identity(handle):
    handle.require_active()
    os.lseek(handle.descriptor, 0, os.SEEK_SET)
    return os.read(handle.descriptor, _IDENTITY_LIMIT + 1)


def _initialize_empty_identity(handle, *, expected):
    content = _read_identity(handle)
    if content:
        if content != expected:
            raise ValueError("Memory coordination identity differs")
        return
    os.lseek(handle.descriptor, 0, os.SEEK_SET)
    if os.write(handle.descriptor, expected) != len(expected):
        raise OSError("Memory coordination identity write is incomplete")
    os.fsync(handle.descriptor)


def _validate_identity(handle, *, expected, content):
    handle.require_active()
    if content != expected:
        raise ValueError("Memory coordination identity differs")


def _descriptor_identity(descriptor):
    metadata = os.fstat(descriptor)
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
        or _owned_by_another_user(metadata)
        or metadata.st_mode & 0o077
    ):
        raise OSError("coordination file custody is unsafe")
    return metadata.st_dev, metadata.st_ino


def _open_persistent_lock_file(path):
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        identity = _descriptor_identity(descriptor)
        if _regular_file_identity(path) != identity:
            raise OSError("coordination file identity changed while opening")
        return descriptor, identity
    except BaseException:
        os.close(descriptor)
        raise


def _fence_root(app_home: Path) -> Path:
    if os.name == "nt":
        # The native file owner creates and validates these exact directories
        # while retaining no-reparse ancestor handles through file custody.
        return app_home.joinpath(*_FENCE_ROOT)
    parent = app_home
    for name in _FENCE_ROOT:
        parent = parent / name
        parent.mkdir(mode=0o700, exist_ok=True)
        metadata = parent.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or _owned_by_another_user(metadata)
            or metadata.st_mode & 0o022
            or parent.resolve(strict=True) != parent
        ):
            raise OSError("coordination directory custody is unsafe")
    return parent


def _require_home(app_home: Path) -> Path:
    if not isinstance(app_home, Path):
        raise TypeError("app_home must be a Path")
    home = app_home
    metadata = home.lstat()
    if (
        not home.is_absolute()
        or not stat.S_ISDIR(metadata.st_mode)
        or _owned_by_another_user(metadata)
        or home.resolve(strict=True) != home
    ):
        raise OSError("home custody is unsafe")
    return home


def _fence_digest(
    *,
    kind: str,
    provider_plugin_id: str,
    memory_scope_id: str | None,
) -> str:
    provider = _key_component("provider_plugin_id", provider_plugin_id)
    scope = None if memory_scope_id is None else _key_component("memory_scope_id", memory_scope_id)
    if kind not in {"provider", "scope"} or (kind == "scope") != (scope is not None):
        raise ValueError("active-generation fence kind is invalid")
    encoded = json.dumps(
        {
            "domain": _DIGEST_DOMAIN,
            "kind": kind,
            "memory_scope_id": scope,
            "provider_plugin_id": provider,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _key_component(name: str, value: str) -> str:
    if type(value) is not str or not value or len(value) > 512 or "\x00" in value:
        raise ValueError(f"{name} is invalid")
    value.encode("utf-8", errors="strict")
    return value


def _regular_file_identity(path: Path) -> tuple[int, int]:
    metadata = path.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
        or _owned_by_another_user(metadata)
        or metadata.st_mode & 0o077
    ):
        raise OSError("coordination file custody is unsafe")
    return (metadata.st_dev, metadata.st_ino)


def _owned_by_another_user(metadata: os.stat_result) -> bool:
    effective_user_id = getattr(os, "geteuid", None)
    return callable(effective_user_id) and metadata.st_uid != effective_user_id()


def _release_handles_no_raise(handles: list[_FileFenceHandle]) -> None:
    for handle in reversed(handles):
        with suppress(BaseException):
            handle.release()


def _unavailable() -> MemoryActiveGenerationFenceUnavailable:
    return MemoryActiveGenerationFenceUnavailable(MEMORY_ACTIVE_GENERATION_FENCE_UNAVAILABLE_REASON)


__all__: tuple[str, ...] = ()
