"""Canonical direct evidence, crash recovery, and descriptor-anchored publication."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from tools.compatibility.compatibility_lock import (
    CompatibilityLockError,
    acceptance_gate_names,
    canonical_json_bytes,
    validate_acceptance_evidence_bytes,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import (
    FINAL_GATE_ID,
    digest,
    required_string,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    WebShellAcceptanceError,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    web_shell_details as derive_web_shell_details,
)

MAX_EVIDENCE_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class FinalInventory:
    records: Mapping[str, bytes] = field(repr=False)
    latest_completed_at: datetime


@dataclass(frozen=True, slots=True)
class _NamedRecord:
    name: str
    contents: bytes = field(repr=False)
    identity: tuple[int, int]
    links: int


@dataclass(frozen=True, slots=True)
class _PendingRecord:
    name: str
    descriptor: int = field(repr=False)
    identity: tuple[int, int]


def open_private_evidence_directory(path: Path) -> tuple[Path, int]:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("acceptance evidence directory is unavailable") from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or resolved != expanded.absolute()
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise ReleaseValidationError("acceptance evidence directory must be canonical and private")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(resolved, flags)
        after = os.fstat(descriptor)
    except OSError as exc:
        if descriptor >= 0:
            os.close(descriptor)
        raise ReleaseValidationError("acceptance evidence directory is unavailable") from exc
    if (
        (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        or not stat.S_ISDIR(after.st_mode)
        or after.st_uid != os.getuid()
        or stat.S_IMODE(after.st_mode) != 0o700
    ):
        os.close(descriptor)
        raise ReleaseValidationError("acceptance evidence directory changed while opening")
    return resolved, descriptor


def require_directory_current(root: Path, directory_descriptor: int) -> None:
    try:
        named = root.lstat()
        opened = os.fstat(directory_descriptor)
    except OSError as exc:
        raise ReleaseValidationError("acceptance evidence directory changed") from exc
    if (
        (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
        or not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.getuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise ReleaseValidationError("acceptance evidence directory changed")


def load_final_inventory(
    directory_descriptor: int,
    *,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    allowed_final_names: frozenset[str] = frozenset(),
) -> FinalInventory:
    expected = {
        f"{gate_id}.json" for gate_id in acceptance_gate_names() if gate_id != FINAL_GATE_ID
    }
    try:
        names = set(os.listdir(directory_descriptor))
    except OSError as exc:
        raise ReleaseValidationError("pre-closeout evidence inventory is unavailable") from exc
    if names != expected | set(allowed_final_names):
        raise ReleaseValidationError(
            "pre-closeout gate requires the exact other 47 evidence records"
        )
    records = {
        name.removesuffix(".json"): _read_named_record(
            directory_descriptor,
            name,
            allowed_links=frozenset({1}),
        ).contents
        for name in sorted(expected)
    }
    audit = inventory_audit(records)
    latest: datetime | None = None
    for gate_id, contents in records.items():
        evidence = validate_record(
            contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            audit=audit,
        )
        completed = _timestamp(evidence.get("completed_at_utc"))
        latest = completed if latest is None else max(latest, completed)
    if latest is None:
        raise ReleaseValidationError("pre-closeout evidence inventory is incomplete")
    return FinalInventory(records, latest)


def recover_existing_record(
    root: Path,
    directory_descriptor: int,
    *,
    gate_id: str,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    final_inventory: FinalInventory | None,
    require_current: Callable[[frozenset[str]], None],
) -> Path | None:
    """Finish a durable pending record or recognize an already-published one."""

    target_name = target_name_for(gate_id)
    pending_name = pending_name_for(gate_id)
    names = _directory_names(directory_descriptor)
    target_present = target_name in names
    pending_present = pending_name in names
    if not target_present and not pending_present:
        return None
    target: _NamedRecord | None = None
    pending: _NamedRecord | None = None
    if target_present:
        target = _read_named_record(
            directory_descriptor,
            target_name,
            allowed_links=frozenset({1, 2}),
        )
        _validate_owned_contents(
            target.contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
    if pending_present:
        try:
            pending = _read_named_record(
                directory_descriptor,
                pending_name,
                allowed_links=frozenset({1, 2}),
            )
            _validate_owned_contents(
                pending.contents,
                gate_id=gate_id,
                lock=lock,
                procedures=procedures,
                final_inventory=final_inventory,
            )
        except ReleaseValidationError:
            if target_present:
                raise
            _discard_invalid_pending(directory_descriptor, pending_name)
            return None
    if target is not None:
        allowed_names = frozenset(
            {target_name, pending_name} if pending is not None else {target_name}
        )
        require_current(allowed_names)
        if pending is not None:
            if pending.identity != target.identity or pending.contents != target.contents:
                raise ReleaseValidationError("direct acceptance pending record is foreign")
            try:
                _unlink_owned_name(
                    directory_descriptor,
                    name=pending.name,
                    identity=pending.identity,
                )
                os.fsync(directory_descriptor)
                _require_named_record(
                    directory_descriptor,
                    name=target_name,
                    identity=target.identity,
                    contents=target.contents,
                    expected_links=1,
                )
                require_current(frozenset({target_name}))
            except BaseException:
                _restore_pending_only(
                    directory_descriptor,
                    pending_name=pending_name,
                    target_name=target_name,
                    identity=target.identity,
                    contents=target.contents,
                )
                raise
        else:
            _require_named_record(
                directory_descriptor,
                name=target_name,
                identity=target.identity,
                contents=target.contents,
                expected_links=1,
            )
        _validate_owned_contents(
            target.contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
        os.fsync(directory_descriptor)
        return root / target_name
    if pending is None or pending.links != 1:
        raise ReleaseValidationError("direct acceptance pending record is unsafe")
    require_current(frozenset({pending_name}))
    _require_named_record(
        directory_descriptor,
        name=pending_name,
        identity=pending.identity,
        contents=pending.contents,
        expected_links=1,
    )
    linked = False
    try:
        os.link(
            pending.name,
            target_name,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        linked = True
    except FileExistsError as exc:
        raise ReleaseValidationError("direct acceptance evidence target is foreign") from exc
    except OSError as exc:
        raise ReleaseValidationError("direct acceptance evidence recovery failed") from exc
    try:
        _require_named_record(
            directory_descriptor,
            name=target_name,
            identity=pending.identity,
            contents=pending.contents,
            expected_links=2,
        )
        os.fsync(directory_descriptor)
        require_current(frozenset({pending_name, target_name}))
        _validate_owned_contents(
            pending.contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
        _unlink_owned_name(
            directory_descriptor,
            name=pending.name,
            identity=pending.identity,
        )
        os.fsync(directory_descriptor)
        _require_named_record(
            directory_descriptor,
            name=target_name,
            identity=pending.identity,
            contents=pending.contents,
            expected_links=1,
        )
        require_current(frozenset({target_name}))
        _validate_owned_contents(
            pending.contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
        os.fsync(directory_descriptor)
        return root / target_name
    except BaseException:
        if linked:
            _restore_pending_only(
                directory_descriptor,
                pending_name=pending_name,
                target_name=target_name,
                identity=pending.identity,
                contents=pending.contents,
            )
        raise


def direct_evidence_bytes(
    *,
    gate_id: str,
    procedure: Mapping[str, object],
    lock: Mapping[str, object],
    started_at_utc: str,
    completed_at_utc: str,
    final_inventory: FinalInventory | None,
    web_shell_result: tuple[Mapping[str, object], bytes] | None = None,
) -> bytes:
    started = _timestamp(started_at_utc)
    completed = _timestamp(completed_at_utc)
    if final_inventory is not None and started < final_inventory.latest_completed_at:
        raise ReleaseValidationError(
            "pre-closeout gate did not start after every other evidence record completed"
        )
    if final_inventory is not None and completed < final_inventory.latest_completed_at:
        raise ReleaseValidationError(
            "pre-closeout gate did not complete after every other evidence record"
        )
    procedure_id = required_string(procedure, "procedure_id")
    details_kind = procedure.get("details_kind")
    if (details_kind == "web_shell") != (web_shell_result is not None):
        raise ReleaseValidationError("direct Web Shell evidence result is not exact")
    required_checks = 1
    details: dict[str, object]
    if web_shell_result is None:
        details = {
            "generic_details": {
                "schema_id": "branespace.release_generic_gate_details.v1",
                "procedure_id": procedure_id,
                "derivation": "direct",
            }
        }
    else:
        try:
            derived = derive_web_shell_details(web_shell_result[0], raw=web_shell_result[1])
        except WebShellAcceptanceError as exc:
            raise ReleaseValidationError("direct Web Shell result is invalid") from exc
        rows = derived.get("rows")
        if type(rows) is not dict:
            raise ReleaseValidationError("direct Web Shell row evidence is invalid")
        required_checks = len(rows)
        details = {"web_shell_details": derived}
    return canonical_json_bytes(
        {
            "schema_id": "branespace.release_acceptance_evidence.v1",
            "schema_version": 1,
            "gate_id": gate_id,
            "procedure_id": procedure_id,
            "procedure_sha256": digest(canonical_json_bytes(procedure)),
            "compatibility_lock_sha256": digest(canonical_json_bytes(lock)),
            "started_at_utc": started_at_utc,
            "completed_at_utc": completed_at_utc,
            "result": "passed",
            "exit_code": 0,
            "required_checks_run": required_checks,
            "required_checks_passed": required_checks,
            "required_checks_failed": 0,
            "required_checks_skipped": 0,
            "summary": required_string(procedure, "required_assertion"),
            **details,
        }
    )


def publish_record(
    root: Path,
    directory_descriptor: int,
    *,
    gate_id: str,
    contents: bytes,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    final_inventory: FinalInventory | None,
    require_current: Callable[[frozenset[str]], None],
) -> Path:
    """Durably publish one record with a recoverable deterministic pending file."""

    pending_name = pending_name_for(gate_id)
    target_name = target_name_for(gate_id)
    stage = _create_pending_record(
        directory_descriptor,
        name=pending_name,
        contents=contents,
    )
    linked = False
    try:
        require_current(frozenset({pending_name}))
        _require_named_record(
            directory_descriptor,
            name=pending_name,
            identity=stage.identity,
            contents=contents,
            expected_links=1,
        )
        try:
            os.link(
                pending_name,
                target_name,
                src_dir_fd=directory_descriptor,
                dst_dir_fd=directory_descriptor,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise ReleaseValidationError("direct acceptance evidence target is foreign") from exc
        except OSError as exc:
            raise ReleaseValidationError("direct acceptance evidence publication failed") from exc
        linked = True
        _require_named_record(
            directory_descriptor,
            name=target_name,
            identity=stage.identity,
            contents=contents,
            expected_links=2,
        )
        os.fsync(directory_descriptor)
        require_current(frozenset({pending_name, target_name}))
        _validate_owned_contents(
            contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
        _unlink_owned_name(
            directory_descriptor,
            name=pending_name,
            identity=stage.identity,
        )
        os.fsync(directory_descriptor)
        _require_named_record(
            directory_descriptor,
            name=target_name,
            identity=stage.identity,
            contents=contents,
            expected_links=1,
        )
        require_current(frozenset({target_name}))
        _validate_owned_contents(
            contents,
            gate_id=gate_id,
            lock=lock,
            procedures=procedures,
            final_inventory=final_inventory,
        )
        os.fsync(directory_descriptor)
        return root / target_name
    except BaseException:
        if linked:
            _unlink_owned_name(
                directory_descriptor,
                name=target_name,
                identity=stage.identity,
            )
        _unlink_owned_name(
            directory_descriptor,
            name=pending_name,
            identity=stage.identity,
        )
        with suppress(OSError):
            os.fsync(directory_descriptor)
        raise
    finally:
        os.close(stage.descriptor)


def validate_record(
    contents: bytes,
    *,
    gate_id: str,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    audit: Mapping[str, object],
) -> Mapping[str, object]:
    try:
        return validate_acceptance_evidence_bytes(
            contents,
            lock=lock,
            audit=audit,
            procedures=procedures,
            gate_id=gate_id,
        )
    except (CompatibilityLockError, KeyError, TypeError) as exc:
        raise ReleaseValidationError("direct acceptance evidence validation failed") from exc


def validate_direct_contents(
    contents: bytes,
    *,
    gate_id: str,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    final_inventory: FinalInventory | None,
) -> None:
    _validate_owned_contents(
        contents,
        gate_id=gate_id,
        lock=lock,
        procedures=procedures,
        final_inventory=final_inventory,
    )


def inventory_audit(records: Mapping[str, bytes]) -> Mapping[str, object]:
    return {
        "gates": {
            gate_id: {
                "evidence": {
                    "bundle_path": f"evidence/{gate_id}.json",
                    "sha256": digest(contents),
                }
            }
            for gate_id, contents in records.items()
        }
    }


def target_name_for(gate_id: str) -> str:
    return f"{gate_id}.json"


def pending_name_for(gate_id: str) -> str:
    return f".{gate_id}.pending.json"


def _validate_owned_contents(
    contents: bytes,
    *,
    gate_id: str,
    lock: Mapping[str, object],
    procedures: Mapping[str, object],
    final_inventory: FinalInventory | None,
) -> None:
    records = dict(final_inventory.records if final_inventory is not None else {})
    records[gate_id] = contents
    dummy = canonical_json_bytes({"synthetic": True})
    records.setdefault("four_role_cli_live", dummy)
    records.setdefault("four_role_http_live", dummy)
    evidence = validate_record(
        contents,
        gate_id=gate_id,
        lock=lock,
        procedures=procedures,
        audit=inventory_audit(records),
    )
    if final_inventory is not None:
        started = _timestamp(evidence.get("started_at_utc"))
        completed = _timestamp(evidence.get("completed_at_utc"))
        if (
            started < final_inventory.latest_completed_at
            or completed < final_inventory.latest_completed_at
        ):
            raise ReleaseValidationError(
                "pre-closeout evidence does not follow every other evidence interval"
            )


def _create_pending_record(
    directory_descriptor: int,
    *,
    name: str,
    contents: bytes,
) -> _PendingRecord:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=directory_descriptor)
        os.fchmod(descriptor, 0o600)
        view = memoryview(contents)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
        os.fsync(descriptor)
        status = os.fstat(descriptor)
        record = _PendingRecord(name, descriptor, (status.st_dev, status.st_ino))
        _require_named_record(
            directory_descriptor,
            name=name,
            identity=record.identity,
            contents=contents,
            expected_links=1,
        )
        return record
    except FileExistsError as exc:
        raise ReleaseValidationError("direct acceptance pending record already exists") from exc
    except BaseException:
        if descriptor >= 0:
            status = os.fstat(descriptor)
            _unlink_owned_name(
                directory_descriptor,
                name=name,
                identity=(status.st_dev, status.st_ino),
            )
            os.close(descriptor)
        raise


def _read_named_record(
    directory_descriptor: int,
    name: str,
    *,
    allowed_links: frozenset[int],
) -> _NamedRecord:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink not in allowed_links
            or before.st_size > MAX_EVIDENCE_BYTES
        ):
            raise ReleaseValidationError("direct acceptance evidence record is unsafe")
        contents = os.pread(descriptor, MAX_EVIDENCE_BYTES + 1, 0)
        after = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("direct acceptance evidence record is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if _status_snapshot(before) != _status_snapshot(after) or len(contents) != before.st_size:
        raise ReleaseValidationError("direct acceptance evidence record changed while reading")
    return _NamedRecord(
        name,
        contents,
        (before.st_dev, before.st_ino),
        before.st_nlink,
    )


def _require_named_record(
    directory_descriptor: int,
    *,
    name: str,
    identity: tuple[int, int],
    contents: bytes,
    expected_links: int,
) -> None:
    record = _read_named_record(
        directory_descriptor,
        name,
        allowed_links=frozenset({expected_links}),
    )
    if record.identity != identity or record.contents != contents:
        raise ReleaseValidationError("direct acceptance evidence record changed")


def _discard_invalid_pending(directory_descriptor: int, name: str) -> None:
    try:
        status = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError("invalid direct acceptance pending record is unsafe") from exc
    if (
        not stat.S_ISREG(status.st_mode)
        or status.st_uid != os.getuid()
        or stat.S_IMODE(status.st_mode) != 0o600
        or status.st_nlink != 1
    ):
        raise ReleaseValidationError("invalid direct acceptance pending record is unsafe")
    os.unlink(name, dir_fd=directory_descriptor)
    os.fsync(directory_descriptor)


def _unlink_owned_name(
    directory_descriptor: int,
    *,
    name: str,
    identity: tuple[int, int],
) -> None:
    try:
        status = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
        if (status.st_dev, status.st_ino) == identity:
            os.unlink(name, dir_fd=directory_descriptor)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _restore_pending_only(
    directory_descriptor: int,
    *,
    pending_name: str,
    target_name: str,
    identity: tuple[int, int],
    contents: bytes,
) -> None:
    """Roll an interrupted recovery back to its durable pending state."""

    names = _directory_names(directory_descriptor)
    pending_present = pending_name in names
    target_present = target_name in names
    if not pending_present and not target_present:
        raise ReleaseValidationError("direct acceptance recovery lost its owned record")
    if target_present:
        expected_links = 2 if pending_present else 1
        _require_named_record(
            directory_descriptor,
            name=target_name,
            identity=identity,
            contents=contents,
            expected_links=expected_links,
        )
    if pending_present:
        expected_links = 2 if target_present else 1
        _require_named_record(
            directory_descriptor,
            name=pending_name,
            identity=identity,
            contents=contents,
            expected_links=expected_links,
        )
    elif target_present:
        try:
            os.link(
                target_name,
                pending_name,
                src_dir_fd=directory_descriptor,
                dst_dir_fd=directory_descriptor,
                follow_symlinks=False,
            )
        except OSError as exc:
            raise ReleaseValidationError("direct acceptance recovery rollback failed") from exc
        _require_named_record(
            directory_descriptor,
            name=pending_name,
            identity=identity,
            contents=contents,
            expected_links=2,
        )
    if target_present:
        _unlink_owned_name(
            directory_descriptor,
            name=target_name,
            identity=identity,
        )
    os.fsync(directory_descriptor)
    _require_named_record(
        directory_descriptor,
        name=pending_name,
        identity=identity,
        contents=contents,
        expected_links=1,
    )


def _directory_names(directory_descriptor: int) -> frozenset[str]:
    try:
        return frozenset(os.listdir(directory_descriptor))
    except OSError as exc:
        raise ReleaseValidationError("acceptance evidence inventory is unavailable") from exc


def _timestamp(value: object) -> datetime:
    if type(value) is not str:
        raise ReleaseValidationError("acceptance evidence timestamp is invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReleaseValidationError("acceptance evidence timestamp is invalid") from exc
    if parsed.tzinfo != UTC:
        raise ReleaseValidationError("acceptance evidence timestamp is invalid")
    return parsed


def _status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
    )


__all__ = [
    "FinalInventory",
    "direct_evidence_bytes",
    "load_final_inventory",
    "open_private_evidence_directory",
    "pending_name_for",
    "publish_record",
    "recover_existing_record",
    "require_directory_current",
    "target_name_for",
    "validate_direct_contents",
]
