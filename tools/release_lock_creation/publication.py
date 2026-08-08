"""Crash-recoverable deterministic publication for a compatibility lock."""

from __future__ import annotations

import fcntl
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

MAX_LOCK_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _Record:
    identity: tuple[int, int]
    links: int
    contents: bytes | None
    state: tuple[int, ...]


class LockPublication:
    """Own one output transaction while a nonblocking parent lock is held."""

    def __init__(self, destination: Path, expected_bytes: bytes) -> None:
        if (
            not destination.is_absolute()
            or type(expected_bytes) is not bytes
            or not expected_bytes
            or len(expected_bytes) > MAX_LOCK_BYTES
        ):
            raise ReleaseValidationError("compatibility lock publication input is invalid")
        self.destination = destination
        self.pending = destination.with_name(f".{destination.name}.pending")
        self.expected_bytes = expected_bytes
        self._directory_descriptor = -1
        self._parent_identity: tuple[int, int] | None = None
        self._pending_identity: tuple[int, int] | None = None
        self._target_identity: tuple[int, int] | None = None
        self._completed = False

    def __enter__(self) -> LockPublication:
        self._open_and_lock_parent()
        try:
            self._prepare()
        except BaseException:
            try:
                self._cleanup_after_failure()
            except ReleaseValidationError as cleanup_error:
                self._close_parent()
                raise ReleaseValidationError(
                    "compatibility lock preparation failed and cleanup was incomplete"
                ) from cleanup_error
            self._close_parent()
            raise
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        final_present = self._target_identity is not None
        try:
            if exc_type is not None or not self._completed:
                self._cleanup_after_failure()
        except ReleaseValidationError as cleanup_error:
            if final_present:
                raise ReleaseValidationError(
                    "compatibility lock reached its final namespace but cleanup failed; "
                    "preserve every record and treat the output as unqualified"
                ) from cleanup_error
            raise
        finally:
            self._close_parent()
        if exc_type is not None and final_present:
            raise ReleaseValidationError(
                "compatibility lock reached its final namespace but qualification failed; "
                "preserve the output and treat it as unqualified"
            ) from exc
        return False

    @property
    def validation_path(self) -> Path:
        """Return the exact staged or already-final record for lock loaders."""

        if self._target_identity is not None:
            return self.destination
        if self._pending_identity is None:
            raise ReleaseValidationError("compatibility lock pending custody was lost")
        return self.pending

    def publish_or_recognize(self) -> Path:
        """No-replace publish, or finish/recognize an exact prior publication."""

        self._require_parent_current()
        if self._target_identity is not None:
            target = self._read_record(
                self.destination.name,
                allowed_links=frozenset({1, 2}),
            )
            if target.identity != self._target_identity or target.contents != self.expected_bytes:
                raise ReleaseValidationError("compatibility lock final record changed")
            if self._pending_identity is not None:
                pending = self._read_record(
                    self.pending.name,
                    allowed_links=frozenset({2}),
                )
                if (
                    target.links != 2
                    or pending.identity != target.identity
                    or pending.contents != self.expected_bytes
                ):
                    raise ReleaseValidationError("compatibility lock linked recovery is unsafe")
                self._unlink_exact(self.pending.name, pending)
                self._pending_identity = None
                self._fsync_parent()
            self._fsync_record(self.destination.name, target)
            self._fsync_parent()
            self._require_final(expected_identity=target.identity)
            self._completed = True
            return self.destination

        pending_identity = self._pending_identity
        if pending_identity is None:
            raise ReleaseValidationError("compatibility lock pending custody was lost")
        pending = self._read_record(self.pending.name, allowed_links=frozenset({1}))
        if pending.identity != pending_identity or pending.contents != self.expected_bytes:
            raise ReleaseValidationError("compatibility lock pending record changed")
        self._require_parent_current()
        try:
            os.link(
                self.pending.name,
                self.destination.name,
                src_dir_fd=self._directory_descriptor,
                dst_dir_fd=self._directory_descriptor,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise ReleaseValidationError(
                f"release output already exists: {self.destination}"
            ) from exc
        except OSError as exc:
            raise ReleaseValidationError(
                "compatibility lock no-replace publication failed"
            ) from exc
        self._target_identity = pending_identity
        linked_target = self._read_record(
            self.destination.name,
            allowed_links=frozenset({2}),
        )
        linked_pending = self._read_record(
            self.pending.name,
            allowed_links=frozenset({2}),
        )
        if (
            linked_target.identity != pending_identity
            or linked_pending.identity != pending_identity
            or linked_target.contents != self.expected_bytes
            or linked_pending.contents != self.expected_bytes
        ):
            raise ReleaseValidationError("linked compatibility lock changed")
        self._fsync_parent()
        self._unlink_exact(self.pending.name, linked_pending)
        self._pending_identity = None
        self._fsync_parent()
        final = self._require_final(expected_identity=pending_identity)
        self._target_identity = final.identity
        self._completed = True
        return self.destination

    def _prepare(self) -> None:
        names = self._directory_names()
        target_present = self.destination.name in names
        pending_present = self.pending.name in names
        target: _Record | None = None
        pending: _Record | None = None
        if target_present:
            target = self._read_record(
                self.destination.name,
                allowed_links=frozenset({1, 2}),
            )
            if target.contents != self.expected_bytes:
                raise ReleaseValidationError(f"release output already exists: {self.destination}")
        if pending_present:
            pending = self._read_record(
                self.pending.name,
                allowed_links=frozenset({1, 2}),
            )
        if target is not None:
            if pending is None:
                if target.links != 1:
                    raise ReleaseValidationError("compatibility lock final record is unsafe")
            elif (
                target.links != 2
                or pending.links != 2
                or pending.identity != target.identity
                or pending.contents != self.expected_bytes
            ):
                raise ReleaseValidationError("compatibility lock recovery records conflict")
            self._target_identity = target.identity
            self._pending_identity = pending.identity if pending is not None else None
            if pending is not None:
                self._fsync_record(self.destination.name, target)
                self._fsync_parent()
                self._unlink_exact(self.pending.name, pending)
                self._pending_identity = None
                self._fsync_parent()
                self._require_final(expected_identity=target.identity)
            self._require_parent_current()
            return
        if pending is not None:
            if pending.links != 1:
                raise ReleaseValidationError("compatibility lock pending record is unsafe")
            if pending.contents == self.expected_bytes:
                self._pending_identity = pending.identity
                self._require_parent_current()
                return
            self._unlink_exact(self.pending.name, pending)
            self._fsync_parent()
        self._pending_identity = self._create_pending()
        self._require_parent_current()

    def _create_pending(self) -> tuple[int, int]:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = -1
        identity: tuple[int, int] | None = None
        try:
            descriptor = os.open(
                self.pending.name,
                flags,
                0o600,
                dir_fd=self._directory_descriptor,
            )
            os.fchmod(descriptor, 0o600)
            opened = os.fstat(descriptor)
            identity = (opened.st_dev, opened.st_ino)
            remaining = memoryview(self.expected_bytes)
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("short compatibility lock write")
                remaining = remaining[written:]
            os.fsync(descriptor)
            status = os.fstat(descriptor)
            identity = (status.st_dev, status.st_ino)
        except FileExistsError as exc:
            raise ReleaseValidationError("compatibility lock pending record is busy") from exc
        except OSError as exc:
            if identity is not None:
                try:
                    self._unlink_created_identity(self.pending.name, identity)
                    self._fsync_parent()
                except ReleaseValidationError as cleanup_error:
                    raise ReleaseValidationError(
                        "compatibility lock staging failed and cleanup was incomplete"
                    ) from cleanup_error
            raise ReleaseValidationError("compatibility lock staging failed") from exc
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        if identity is None:
            raise ReleaseValidationError("compatibility lock pending identity is unavailable")
        try:
            found = self._read_record(self.pending.name, allowed_links=frozenset({1}))
            if found.identity != identity or found.contents != self.expected_bytes:
                raise ReleaseValidationError("compatibility lock pending record changed")
            self._fsync_parent()
            return identity
        except BaseException:
            try:
                self._unlink_created_identity(self.pending.name, identity)
                self._fsync_parent()
            except ReleaseValidationError as cleanup_error:
                raise ReleaseValidationError(
                    "compatibility lock pending qualification failed and cleanup was incomplete"
                ) from cleanup_error
            raise

    def _read_record(self, name: str, *, allowed_links: frozenset[int]) -> _Record:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = -1
        try:
            descriptor = os.open(name, flags, dir_fd=self._directory_descriptor)
            before = os.fstat(descriptor)
            mode = stat.S_IMODE(before.st_mode)
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_uid != os.geteuid()
                or mode != 0o600
                or before.st_nlink not in allowed_links
                or before.st_size < 0
                or before.st_size > MAX_LOCK_BYTES
            ):
                raise ReleaseValidationError("compatibility lock publication record is unsafe")
            contents: bytes | None = None
            if before.st_size == len(self.expected_bytes):
                chunks = bytearray()
                while chunk := os.read(descriptor, min(1024 * 1024, before.st_size + 1)):
                    chunks.extend(chunk)
                    if len(chunks) > before.st_size:
                        raise ReleaseValidationError(
                            "compatibility lock publication record changed"
                        )
                contents = bytes(chunks)
            after = os.fstat(descriptor)
            named = os.stat(name, dir_fd=self._directory_descriptor, follow_symlinks=False)
            if _stable_state(before) != _stable_state(after) or _stable_state(
                after
            ) != _stable_state(named):
                raise ReleaseValidationError("compatibility lock publication record changed")
            return _Record(
                (after.st_dev, after.st_ino),
                after.st_nlink,
                contents,
                _stable_state(after),
            )
        except FileNotFoundError as exc:
            raise ReleaseValidationError(
                "compatibility lock publication record disappeared"
            ) from exc
        except OSError as exc:
            raise ReleaseValidationError(
                "compatibility lock publication record is unavailable"
            ) from exc
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def _require_final(self, *, expected_identity: tuple[int, int]) -> _Record:
        final = self._read_record(self.destination.name, allowed_links=frozenset({1}))
        if final.identity != expected_identity or final.contents != self.expected_bytes:
            raise ReleaseValidationError("published compatibility lock changed")
        self._require_parent_current()
        return final

    def _fsync_record(self, name: str, expected: _Record) -> None:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = -1
        try:
            descriptor = os.open(name, flags, dir_fd=self._directory_descriptor)
            before = os.fstat(descriptor)
            if _stable_state(before) != expected.state:
                raise ReleaseValidationError("compatibility lock publication record changed")
            os.fsync(descriptor)
            after = os.fstat(descriptor)
            named = os.stat(name, dir_fd=self._directory_descriptor, follow_symlinks=False)
            if _stable_state(after) != expected.state or _stable_state(named) != expected.state:
                raise ReleaseValidationError("compatibility lock publication record changed")
        except OSError as exc:
            raise ReleaseValidationError(
                "compatibility lock publication record is not durable"
            ) from exc
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def _cleanup_after_failure(self) -> None:
        if self._directory_descriptor < 0 or self._pending_identity is None:
            return
        if self.pending.name not in self._directory_names():
            self._pending_identity = None
            return
        pending = self._read_record(
            self.pending.name,
            allowed_links=frozenset({1, 2}),
        )
        if pending.identity != self._pending_identity:
            raise ReleaseValidationError("compatibility lock pending cleanup lost custody")
        self._unlink_exact(self.pending.name, pending)
        self._pending_identity = None
        self._fsync_parent()

    def _unlink_exact(self, name: str, expected: _Record) -> None:
        current = self._read_record(name, allowed_links=frozenset({expected.links}))
        if current != expected:
            raise ReleaseValidationError("compatibility lock publication name changed")
        try:
            os.unlink(name, dir_fd=self._directory_descriptor)
        except OSError as exc:
            raise ReleaseValidationError("compatibility lock publication cleanup failed") from exc

    def _unlink_created_identity(self, name: str, identity: tuple[int, int]) -> None:
        try:
            found = os.stat(name, dir_fd=self._directory_descriptor, follow_symlinks=False)
            if (
                (found.st_dev, found.st_ino) != identity
                or not stat.S_ISREG(found.st_mode)
                or found.st_uid != os.geteuid()
                or stat.S_IMODE(found.st_mode) != 0o600
                or found.st_nlink != 1
            ):
                raise ReleaseValidationError("compatibility lock pending cleanup lost custody")
            os.unlink(name, dir_fd=self._directory_descriptor)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise ReleaseValidationError("compatibility lock publication cleanup failed") from exc

    def _open_and_lock_parent(self) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self.destination.parent, flags)
            status = os.fstat(descriptor)
            named = self.destination.parent.lstat()
            mode = stat.S_IMODE(status.st_mode)
            if (
                not stat.S_ISDIR(status.st_mode)
                or (status.st_dev, status.st_ino) != (named.st_dev, named.st_ino)
                or status.st_uid != os.geteuid()
                or mode & 0o022
            ):
                raise ReleaseValidationError("compatibility lock output parent is unsafe")
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            if "descriptor" in locals():
                os.close(descriptor)
            raise ReleaseValidationError("compatibility lock output is busy") from exc
        except BaseException:
            if "descriptor" in locals():
                os.close(descriptor)
            raise
        self._directory_descriptor = descriptor
        self._parent_identity = (status.st_dev, status.st_ino)

    def _require_parent_current(self) -> None:
        try:
            opened = os.fstat(self._directory_descriptor)
            named = self.destination.parent.lstat()
        except OSError as exc:
            raise ReleaseValidationError("compatibility lock output parent changed") from exc
        if (
            self._parent_identity is None
            or (opened.st_dev, opened.st_ino) != self._parent_identity
            or (named.st_dev, named.st_ino) != self._parent_identity
            or not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) & 0o022
        ):
            raise ReleaseValidationError("compatibility lock output parent changed")

    def _directory_names(self) -> frozenset[str]:
        try:
            return frozenset(os.listdir(self._directory_descriptor))
        except OSError as exc:
            raise ReleaseValidationError(
                "compatibility lock output inventory is unavailable"
            ) from exc

    def _fsync_parent(self) -> None:
        try:
            os.fsync(self._directory_descriptor)
        except OSError as exc:
            raise ReleaseValidationError("compatibility lock publication is not durable") from exc
        self._require_parent_current()

    def _close_parent(self) -> None:
        if self._directory_descriptor < 0:
            return
        try:
            fcntl.flock(self._directory_descriptor, fcntl.LOCK_UN)
        finally:
            os.close(self._directory_descriptor)
            self._directory_descriptor = -1


def _stable_state(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


__all__ = ("LockPublication",)
