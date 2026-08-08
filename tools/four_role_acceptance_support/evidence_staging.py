"""Pre-journal staging for crash-safe four-role evidence publication."""

from __future__ import annotations

import os
import stat
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.four_role_acceptance_support.evidence_transaction import (
    MAX_RECORD_BYTES,
    PUBLISHED_GATE_IDS,
)


@dataclass(frozen=True, slots=True)
class PreStagedRecord:
    gate_id: str
    name: str
    descriptor: int = field(repr=False)
    identity: tuple[int, int]
    contents: bytes = field(repr=False)


@dataclass(slots=True)
class PreStagedEvidence:
    root: Path
    parent_descriptor: int = field(repr=False)
    directory_descriptor: int = field(repr=False)
    directory_name: str
    directory_identity: tuple[int, int]
    records: tuple[PreStagedRecord, ...]
    _closed: bool = field(default=False, init=False, repr=False)

    def record(self, gate_id: str) -> PreStagedRecord:
        matches = tuple(item for item in self.records if item.gate_id == gate_id)
        if len(matches) != 1:
            raise FourRoleAcceptanceError("Pre-staged evidence inventory is invalid.")
        return matches[0]


def pre_stage_four_role_evidence(
    evidence_directory: Path,
    *,
    records: Mapping[str, bytes],
) -> PreStagedEvidence:
    """Write every complete stage outside the evidence directory before journaling."""

    normalized = _normalize_records(records)
    evidence_root = _canonical_private_evidence_directory(evidence_directory)
    parent = evidence_root.parent
    parent_descriptor = _open_directory(parent)
    directory_descriptor = -1
    staged: list[PreStagedRecord] = []
    directory_name = ""
    try:
        parent_status = os.fstat(parent_descriptor)
        if _inode(parent.lstat()) != _inode(parent_status):
            raise FourRoleAcceptanceError("Evidence staging parent changed.")
        for _ in range(16):
            directory_name = f".branespace-four-role-stage-{uuid.uuid4().hex}"
            try:
                os.mkdir(directory_name, 0o700, dir_fd=parent_descriptor)
                break
            except FileExistsError:
                continue
        else:
            raise FourRoleAcceptanceError("Evidence pre-staging could not start.")
        directory_descriptor = _open_child_directory(parent_descriptor, directory_name)
        opened = os.fstat(directory_descriptor)
        named = os.stat(directory_name, dir_fd=parent_descriptor, follow_symlinks=False)
        _require_private_directory(opened, device=parent_status.st_dev)
        if _directory_snapshot(opened) != _directory_snapshot(named):
            raise FourRoleAcceptanceError("Evidence pre-staging directory changed.")
        for gate_id in PUBLISHED_GATE_IDS:
            staged.append(
                _write_record(
                    directory_descriptor,
                    gate_id=gate_id,
                    contents=normalized[gate_id],
                )
            )
        os.fsync(directory_descriptor)
        result = PreStagedEvidence(
            root=parent / directory_name,
            parent_descriptor=parent_descriptor,
            directory_descriptor=directory_descriptor,
            directory_name=directory_name,
            directory_identity=_inode(opened),
            records=tuple(staged),
        )
        _require_staging_current(result)
        return result
    except BaseException:
        partial = PreStagedEvidence(
            root=parent / directory_name,
            parent_descriptor=parent_descriptor,
            directory_descriptor=directory_descriptor,
            directory_name=directory_name,
            directory_identity=(0, 0),
            records=tuple(staged),
        )
        _cleanup_partial_staging(partial)
        raise


def link_pre_staged_record(
    staged: PreStagedEvidence,
    *,
    gate_id: str,
    target_name: str,
    target_directory_descriptor: int,
) -> PreStagedRecord:
    if staged._closed:
        raise FourRoleAcceptanceError("Evidence pre-staging is closed.")
    _require_staging_current(staged)
    record = staged.record(gate_id)
    _require_record_current(staged.directory_descriptor, record.name, record)
    try:
        os.link(
            record.name,
            target_name,
            src_dir_fd=staged.directory_descriptor,
            dst_dir_fd=target_directory_descriptor,
            follow_symlinks=False,
        )
    except OSError as exc:
        raise FourRoleAcceptanceError("Evidence pre-stage promotion failed closed.") from exc
    _require_record_current(
        target_directory_descriptor,
        target_name,
        record,
        expected_links=2,
    )
    _require_record_current(
        staged.directory_descriptor,
        record.name,
        record,
        expected_links=2,
    )
    os.unlink(record.name, dir_fd=staged.directory_descriptor)
    _require_record_current(target_directory_descriptor, target_name, record)
    return record


def close_pre_staged_evidence(staged: PreStagedEvidence) -> None:
    if staged._closed:
        return
    failure: BaseException | None = None
    try:
        _require_staging_current(staged)
        for record in staged.records:
            try:
                os.stat(
                    record.name,
                    dir_fd=staged.directory_descriptor,
                    follow_symlinks=False,
                )
            except FileNotFoundError:
                continue
            _require_record_current(staged.directory_descriptor, record.name, record)
            os.unlink(record.name, dir_fd=staged.directory_descriptor)
        if os.listdir(staged.directory_descriptor):
            raise FourRoleAcceptanceError("Evidence pre-staging contains foreign material.")
        current = os.stat(
            staged.directory_name,
            dir_fd=staged.parent_descriptor,
            follow_symlinks=False,
        )
        if _inode(current) != staged.directory_identity:
            raise FourRoleAcceptanceError("Evidence pre-staging directory changed.")
        os.rmdir(staged.directory_name, dir_fd=staged.parent_descriptor)
        os.fsync(staged.parent_descriptor)
    except BaseException as exc:
        failure = exc
    finally:
        staged._closed = True
        for record in staged.records:
            with suppress(OSError):
                os.close(record.descriptor)
        for descriptor in (staged.directory_descriptor, staged.parent_descriptor):
            if descriptor >= 0:
                with suppress(OSError):
                    os.close(descriptor)
    if failure is not None:
        raise failure


def _write_record(descriptor: int, *, gate_id: str, contents: bytes) -> PreStagedRecord:
    name = f"{gate_id}.stage"
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    file_descriptor = -1
    try:
        file_descriptor = os.open(name, flags, 0o600, dir_fd=descriptor)
        os.fchmod(file_descriptor, 0o600)
        view = memoryview(contents)
        while view:
            written = os.write(file_descriptor, view)
            if written <= 0:
                raise OSError("short evidence pre-stage write")
            view = view[written:]
        os.fsync(file_descriptor)
        status = os.fstat(file_descriptor)
        record = PreStagedRecord(
            gate_id=gate_id,
            name=name,
            descriptor=file_descriptor,
            identity=_inode(status),
            contents=contents,
        )
        _require_record_current(descriptor, name, record)
        return record
    except BaseException:
        if file_descriptor >= 0:
            try:
                status = os.fstat(file_descriptor)
                named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if _inode(status) == _inode(named):
                    os.unlink(name, dir_fd=descriptor)
            except OSError:
                pass
            os.close(file_descriptor)
        raise


def _require_record_current(
    descriptor: int,
    name: str,
    record: PreStagedRecord,
    *,
    expected_links: int = 1,
) -> None:
    try:
        before = os.fstat(record.descriptor)
        named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        contents = os.pread(record.descriptor, len(record.contents) + 1, 0)
        after = os.fstat(record.descriptor)
    except OSError as exc:
        raise FourRoleAcceptanceError("Evidence pre-stage changed.") from exc
    if (
        _file_snapshot(before) != _file_snapshot(after)
        or _file_snapshot(before) != _file_snapshot(named)
        or _inode(before) != record.identity
        or not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_nlink != expected_links
        or contents != record.contents
    ):
        raise FourRoleAcceptanceError("Evidence pre-stage changed.")


def _require_staging_current(staged: PreStagedEvidence) -> None:
    try:
        opened = os.fstat(staged.directory_descriptor)
        named = os.stat(
            staged.directory_name,
            dir_fd=staged.parent_descriptor,
            follow_symlinks=False,
        )
    except OSError as exc:
        raise FourRoleAcceptanceError("Evidence pre-staging directory changed.") from exc
    _require_private_directory(opened, device=os.fstat(staged.parent_descriptor).st_dev)
    if (
        _directory_snapshot(opened) != _directory_snapshot(named)
        or _inode(opened) != staged.directory_identity
    ):
        raise FourRoleAcceptanceError("Evidence pre-staging directory changed.")


def _cleanup_partial_staging(staged: PreStagedEvidence) -> None:
    for record in staged.records:
        try:
            os.unlink(record.name, dir_fd=staged.directory_descriptor)
            os.close(record.descriptor)
        except OSError:
            pass
    if staged.directory_descriptor >= 0:
        with suppress(OSError):
            os.close(staged.directory_descriptor)
    if staged.directory_name:
        with suppress(OSError):
            os.rmdir(staged.directory_name, dir_fd=staged.parent_descriptor)
    with suppress(OSError):
        os.close(staged.parent_descriptor)


def _canonical_private_evidence_directory(path: Path) -> Path:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        root = expanded.resolve(strict=True)
    except OSError as exc:
        raise FourRoleAcceptanceError("Acceptance evidence directory is unavailable.") from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or root != expanded.absolute()
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise FourRoleAcceptanceError("Acceptance evidence directory is not private.")
    return root


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(path, flags)
    except OSError as exc:
        raise FourRoleAcceptanceError("Evidence staging directory is unavailable.") from exc


def _open_child_directory(parent: int, name: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise FourRoleAcceptanceError("Evidence staging directory is unavailable.") from exc


def _normalize_records(records: Mapping[str, bytes]) -> dict[str, bytes]:
    if set(records) != set(PUBLISHED_GATE_IDS) or len(records) != len(PUBLISHED_GATE_IDS):
        raise FourRoleAcceptanceError("Evidence pre-staging requires the exact nine gates.")
    normalized: dict[str, bytes] = {}
    for gate_id in PUBLISHED_GATE_IDS:
        contents = records[gate_id]
        if type(contents) is not bytes or not contents or len(contents) > MAX_RECORD_BYTES:
            raise FourRoleAcceptanceError("Evidence pre-stage record is invalid.")
        normalized[gate_id] = contents
    return normalized


def _require_private_directory(status: os.stat_result, *, device: int) -> None:
    if (
        not stat.S_ISDIR(status.st_mode)
        or status.st_dev != device
        or status.st_uid != os.getuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise FourRoleAcceptanceError("Evidence pre-staging directory is not private.")


def _inode(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _directory_snapshot(status: os.stat_result) -> tuple[int, ...]:
    return status.st_dev, status.st_ino, status.st_mode, status.st_uid, status.st_gid


def _file_snapshot(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_size,
        status.st_mtime_ns,
    )
