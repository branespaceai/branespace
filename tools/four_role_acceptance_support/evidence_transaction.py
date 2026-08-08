"""Crash-recoverable publication for the nine four-role evidence files."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import stat
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.four_role_acceptance_support.evidence_transaction_codec import (
    canonical_marker_bytes,
    sha256,
    status_snapshot,
    unique_object,
)
from tools.four_role_acceptance_support.evidence_transaction_codec import (
    next_marker_name as _next_marker_name,
)
from tools.four_role_acceptance_support.evidence_transaction_codec import (
    stage_name as _stage_name,
)
from tools.four_role_acceptance_support.evidence_transaction_codec import (
    write_all as _write_all,
)
from tools.four_role_acceptance_support.evidence_transaction_inputs import (
    normalize_identities,
    normalize_records,
)

PUBLISHED_GATE_IDS = (
    "external_clean_pins",
    "four_role_cli_live",
    "four_role_http_live",
    "memory_revectorization_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "ollama_inference_live",
    "sensitive_content_scan",
    "sqlite_integrity_foreign_keys",
)

MARKER_NAME = ".four-role-acceptance-transaction.json"
MARKER_SCHEMA_ID = "branespace.release_four_role_evidence_transaction.v1"
MAX_MARKER_BYTES = 64 * 1024
MAX_RECORD_BYTES = 16 * 1024 * 1024

_TRANSACTION_ID = re.compile(r"[0-9a-f]{32}")


EvidenceTransactionError = FourRoleAcceptanceError


@dataclass(frozen=True, slots=True)
class EvidenceTransactionEntry:
    gate_id: str
    stage_name: str
    size: int
    sha256: str
    identity: tuple[int, int] | None = None

    @property
    def target_name(self) -> str:
        return f"{self.gate_id}.json"


@dataclass(slots=True)
class EvidenceTransaction:
    root: Path
    directory_descriptor: int = field(repr=False)
    transaction_id: str
    state: str
    entries: tuple[EvidenceTransactionEntry, ...]
    marker_identity: tuple[int, int]
    _closed: bool = field(default=False, init=False, repr=False)

    def stage_name(self, gate_id: str) -> str:
        for entry in self.entries:
            if entry.gate_id == gate_id:
                return entry.stage_name
        raise EvidenceTransactionError("Evidence transaction gate inventory is invalid.")


def recover_four_role_evidence_directory(directory: Path) -> None:
    root, descriptor = _open_private_directory(directory)
    try:
        _lock_directory(descriptor)
        _recover_locked(root, descriptor)
    finally:
        os.close(descriptor)


def begin_four_role_evidence_plan(
    directory: Path,
    *,
    records: Mapping[str, bytes],
    identities: Mapping[str, tuple[int, int]],
) -> EvidenceTransaction:
    normalized = normalize_records(
        records,
        gate_ids=PUBLISHED_GATE_IDS,
        maximum_bytes=MAX_RECORD_BYTES,
    )
    normalized_identities = normalize_identities(
        identities,
        gate_ids=PUBLISHED_GATE_IDS,
    )
    root, descriptor = _open_private_directory(directory)
    try:
        _lock_directory(descriptor)
        _recover_locked(root, descriptor)
        if any(
            _optional_lstat(descriptor, f"{gate_id}.json") is not None
            for gate_id in PUBLISHED_GATE_IDS
        ):
            raise EvidenceTransactionError("Acceptance evidence target already exists.")
        transaction_id = uuid.uuid4().hex
        entries = tuple(
            EvidenceTransactionEntry(
                gate_id=gate_id,
                stage_name=_stage_name(transaction_id, gate_id),
                size=len(normalized[gate_id]),
                sha256=sha256(normalized[gate_id]),
                identity=normalized_identities[gate_id],
            )
            for gate_id in PUBLISHED_GATE_IDS
        )
        marker_bytes = _marker_bytes(
            transaction_id=transaction_id,
            state="plan",
            entries=entries,
        )
        marker_identity = _create_marker(descriptor, MARKER_NAME, marker_bytes)
        os.fsync(descriptor)
        return EvidenceTransaction(
            root=root,
            directory_descriptor=descriptor,
            transaction_id=transaction_id,
            state="plan",
            entries=entries,
            marker_identity=marker_identity,
        )
    except BaseException:
        try:
            _recover_locked(root, descriptor, require_named_directory=False)
        finally:
            os.close(descriptor)
        raise


def promote_four_role_evidence_plan(
    transaction: EvidenceTransaction,
) -> EvidenceTransaction:
    if transaction._closed or transaction.state != "plan":
        raise EvidenceTransactionError("Evidence transaction lifecycle state is invalid.")
    descriptor = transaction.directory_descriptor
    _require_directory_current(transaction.root, descriptor)
    _require_marker_current(transaction)
    entries: list[EvidenceTransactionEntry] = []
    for entry in transaction.entries:
        status = _inspect_name(
            descriptor,
            entry.stage_name,
            expected_size=entry.size,
            expected_sha256=entry.sha256,
            expected_identity=entry.identity,
        )
        if status.st_nlink != 1:
            raise EvidenceTransactionError("Evidence transaction stage ownership is invalid.")
        entries.append(
            EvidenceTransactionEntry(
                gate_id=entry.gate_id,
                stage_name=entry.stage_name,
                size=entry.size,
                sha256=entry.sha256,
                identity=(status.st_dev, status.st_ino),
            )
        )
    publishing_entries = tuple(entries)
    next_name = _next_marker_name(transaction.transaction_id)
    next_bytes = _marker_bytes(
        transaction_id=transaction.transaction_id,
        state="publishing",
        entries=publishing_entries,
    )
    next_identity = _create_marker(descriptor, next_name, next_bytes)
    try:
        _require_marker_current(transaction)
        os.replace(
            next_name,
            MARKER_NAME,
            src_dir_fd=descriptor,
            dst_dir_fd=descriptor,
        )
        os.fsync(descriptor)
        _inspect_marker(
            descriptor,
            MARKER_NAME,
            expected_identity=next_identity,
            expected_contents=next_bytes,
        )
    except BaseException:
        _unlink_if_identity(descriptor, next_name, next_identity)
        raise
    transaction.state = "publishing"
    transaction.entries = publishing_entries
    transaction.marker_identity = next_identity
    return transaction


def commit_four_role_evidence_transaction(transaction: EvidenceTransaction) -> None:
    if transaction._closed or transaction.state != "publishing":
        raise EvidenceTransactionError("Evidence transaction lifecycle state is invalid.")
    descriptor = transaction.directory_descriptor
    try:
        _require_directory_current(transaction.root, descriptor)
        _require_marker_current(transaction)
        for entry in transaction.entries:
            stage, target = _inspect_publishing_entry(
                descriptor,
                entry,
                require_stage=True,
                require_target=True,
            )
            if stage is None or target is None or stage.st_nlink != 2 or target.st_nlink != 2:
                raise EvidenceTransactionError(
                    "Published evidence transaction ownership is invalid."
                )
        os.fsync(descriptor)
        for entry in transaction.entries:
            assert entry.identity is not None
            _unlink_exact_owned_name(
                descriptor,
                entry.stage_name,
                expected_identity=entry.identity,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
            )
        for entry in transaction.entries:
            target = _inspect_name(
                descriptor,
                entry.target_name,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
                expected_identity=entry.identity,
            )
            if target.st_nlink != 1:
                raise EvidenceTransactionError(
                    "Committed evidence transaction ownership is invalid."
                )
        os.fsync(descriptor)
        _require_directory_current(transaction.root, descriptor)
        _unlink_exact_marker(transaction)
        os.fsync(descriptor)
        _require_marker_free(descriptor, transaction.transaction_id)
    except BaseException:
        try:
            _recover_locked(
                transaction.root,
                descriptor,
                require_named_directory=False,
            )
        finally:
            _close_transaction(transaction)
        raise
    _close_transaction(transaction)


def rollback_four_role_evidence_transaction(transaction: EvidenceTransaction) -> None:
    if transaction._closed:
        return
    try:
        _recover_locked(
            transaction.root,
            transaction.directory_descriptor,
            require_named_directory=False,
        )
    finally:
        _close_transaction(transaction)


def _recover_locked(
    root: Path,
    descriptor: int,
    *,
    require_named_directory: bool = True,
) -> None:
    if require_named_directory:
        _require_directory_current(root, descriptor)
    else:
        _require_open_private_directory(descriptor)
    marker_status = _optional_lstat(descriptor, MARKER_NAME)
    if marker_status is None:
        _require_no_orphan_protocol_names(descriptor)
        return
    marker_contents = _read_owned_file(descriptor, MARKER_NAME, maximum=MAX_MARKER_BYTES)[0]
    marker_identity = (marker_status.st_dev, marker_status.st_ino)
    transaction_id, state, entries = _parse_marker(marker_contents)
    _inspect_marker(
        descriptor,
        MARKER_NAME,
        expected_identity=marker_identity,
        expected_contents=marker_contents,
    )
    next_name = _next_marker_name(transaction_id)
    next_status = _optional_lstat(descriptor, next_name)
    if state == "plan":
        if any(_optional_lstat(descriptor, entry.target_name) is not None for entry in entries):
            raise EvidenceTransactionError("Planned evidence transaction has a public target.")
        stages: list[tuple[EvidenceTransactionEntry, tuple[int, int]]] = []
        for entry in entries:
            status = _optional_lstat(descriptor, entry.stage_name)
            if status is None:
                continue
            inspected = _inspect_name(
                descriptor,
                entry.stage_name,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
                expected_identity=entry.identity,
            )
            if inspected.st_nlink not in {1, 2}:
                raise EvidenceTransactionError("Planned evidence stage ownership is invalid.")
            assert entry.identity is not None
            stages.append((entry, entry.identity))
        if next_status is not None:
            next_contents = _read_owned_file(descriptor, next_name, maximum=MAX_MARKER_BYTES)[0]
            next_transaction_id, next_state, next_entries = _parse_marker(next_contents)
            if (
                next_transaction_id != transaction_id
                or next_state != "publishing"
                or next_entries != entries
            ):
                raise EvidenceTransactionError(
                    "Evidence transaction transition marker is unrelated."
                )
            _inspect_marker(
                descriptor,
                next_name,
                expected_identity=(next_status.st_dev, next_status.st_ino),
                expected_contents=next_contents,
            )
        for entry, identity in stages:
            _unlink_exact_owned_name(
                descriptor,
                entry.stage_name,
                expected_identity=identity,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
            )
    else:
        if next_status is not None:
            raise EvidenceTransactionError("Publishing evidence marker has a stale transition.")
        owned: list[tuple[str, EvidenceTransactionEntry, tuple[int, int]]] = []
        for entry in entries:
            stage, target = _inspect_publishing_entry(
                descriptor,
                entry,
                require_stage=False,
                require_target=False,
            )
            if stage is None and target is None:
                raise EvidenceTransactionError("Publishing evidence ownership is incomplete.")
            present = int(stage is not None) + int(target is not None)
            for name, status in ((entry.stage_name, stage), (entry.target_name, target)):
                if status is None:
                    continue
                if status.st_nlink != present:
                    raise EvidenceTransactionError("Publishing evidence link custody is invalid.")
                assert entry.identity is not None
                owned.append((name, entry, entry.identity))
        for name, entry, identity in owned:
            _unlink_exact_owned_name(
                descriptor,
                name,
                expected_identity=identity,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
            )
    if next_status is not None:
        _unlink_exact_marker_name(
            descriptor,
            next_name,
            identity=(next_status.st_dev, next_status.st_ino),
        )
    _unlink_exact_marker_name(descriptor, MARKER_NAME, identity=marker_identity)
    os.fsync(descriptor)
    _require_marker_free(descriptor, transaction_id)


def _inspect_publishing_entry(
    descriptor: int,
    entry: EvidenceTransactionEntry,
    *,
    require_stage: bool,
    require_target: bool,
) -> tuple[os.stat_result | None, os.stat_result | None]:
    if entry.identity is None:
        raise EvidenceTransactionError("Publishing evidence marker omits inode ownership.")
    results: list[os.stat_result | None] = []
    for name, required in (
        (entry.stage_name, require_stage),
        (entry.target_name, require_target),
    ):
        if _optional_lstat(descriptor, name) is None:
            if required:
                raise EvidenceTransactionError("Publishing evidence material is missing.")
            results.append(None)
            continue
        results.append(
            _inspect_name(
                descriptor,
                name,
                expected_size=entry.size,
                expected_sha256=entry.sha256,
                expected_identity=entry.identity,
            )
        )
    return results[0], results[1]


def _marker_bytes(
    *,
    transaction_id: str,
    state: str,
    entries: tuple[EvidenceTransactionEntry, ...],
) -> bytes:
    value = {
        "schema_id": MARKER_SCHEMA_ID,
        "schema_version": 1,
        "transaction_id": transaction_id,
        "state": state,
        "records": [
            {
                "gate_id": entry.gate_id,
                "stage_name": entry.stage_name,
                "size": entry.size,
                "sha256": entry.sha256,
                "st_dev": None if entry.identity is None else entry.identity[0],
                "st_ino": None if entry.identity is None else entry.identity[1],
            }
            for entry in entries
        ],
    }
    return canonical_marker_bytes(value)


def _parse_marker(
    contents: bytes,
) -> tuple[str, str, tuple[EvidenceTransactionEntry, ...]]:
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise EvidenceTransactionError("Evidence transaction marker is invalid.") from exc
    if type(value) is not dict or contents != canonical_marker_bytes(value):
        raise EvidenceTransactionError("Evidence transaction marker is not canonical.")
    if set(value) != {
        "schema_id",
        "schema_version",
        "transaction_id",
        "state",
        "records",
    }:
        raise EvidenceTransactionError("Evidence transaction marker fields are invalid.")
    transaction_id = value.get("transaction_id")
    state = value.get("state")
    if (
        value.get("schema_id") != MARKER_SCHEMA_ID
        or value.get("schema_version") != 1
        or type(transaction_id) is not str
        or _TRANSACTION_ID.fullmatch(transaction_id) is None
        or state not in {"plan", "publishing"}
    ):
        raise EvidenceTransactionError("Evidence transaction marker identity is invalid.")
    records = value.get("records")
    if type(records) is not list or len(records) != len(PUBLISHED_GATE_IDS):
        raise EvidenceTransactionError("Evidence transaction marker inventory is invalid.")
    entries: list[EvidenceTransactionEntry] = []
    for gate_id, record in zip(PUBLISHED_GATE_IDS, records, strict=True):
        if type(record) is not dict or set(record) != {
            "gate_id",
            "stage_name",
            "size",
            "sha256",
            "st_dev",
            "st_ino",
        }:
            raise EvidenceTransactionError("Evidence transaction record fields are invalid.")
        size = record.get("size")
        sha256 = record.get("sha256")
        st_dev = record.get("st_dev")
        st_ino = record.get("st_ino")
        identity_values = (st_dev, st_ino)
        if any(type(item) is not int or item < 0 for item in identity_values) or st_ino == 0:
            raise EvidenceTransactionError("Evidence transaction inode identity is invalid.")
        identity = (st_dev, st_ino)
        if (
            record.get("gate_id") != gate_id
            or record.get("stage_name") != _stage_name(transaction_id, gate_id)
            or type(size) is not int
            or size <= 0
            or size > MAX_RECORD_BYTES
            or type(sha256) is not str
            or re.fullmatch(r"sha256:[0-9a-f]{64}", sha256) is None
        ):
            raise EvidenceTransactionError("Evidence transaction record coordinate is invalid.")
        entries.append(
            EvidenceTransactionEntry(
                gate_id=gate_id,
                stage_name=record["stage_name"],
                size=size,
                sha256=sha256,
                identity=identity,
            )
        )
    return transaction_id, state, tuple(entries)


def _create_marker(descriptor: int, name: str, contents: bytes) -> tuple[int, int]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    marker = -1
    try:
        marker = os.open(name, flags, 0o600, dir_fd=descriptor)
        os.fchmod(marker, 0o600)
        _write_all(marker, contents)
        os.fsync(marker)
        status = os.fstat(marker)
        identity = (status.st_dev, status.st_ino)
        _inspect_marker(
            descriptor,
            name,
            expected_identity=identity,
            expected_contents=contents,
        )
        return identity
    except OSError as exc:
        if marker >= 0:
            status = os.fstat(marker)
            _unlink_if_identity(descriptor, name, (status.st_dev, status.st_ino))
        raise EvidenceTransactionError("Evidence transaction marker could not be created.") from exc
    finally:
        if marker >= 0:
            os.close(marker)


def _inspect_marker(
    descriptor: int,
    name: str,
    *,
    expected_identity: tuple[int, int],
    expected_contents: bytes,
) -> None:
    contents, before = _read_owned_file(descriptor, name, maximum=MAX_MARKER_BYTES)
    if (
        (before.st_dev, before.st_ino) != expected_identity
        or before.st_nlink != 1
        or contents != expected_contents
    ):
        raise EvidenceTransactionError("Evidence transaction marker changed.")


def _inspect_name(
    descriptor: int,
    name: str,
    *,
    expected_size: int,
    expected_sha256: str,
    expected_identity: tuple[int, int] | None,
) -> os.stat_result:
    contents, status = _read_owned_file(descriptor, name, maximum=MAX_RECORD_BYTES)
    if (
        status.st_size != expected_size
        or sha256(contents) != expected_sha256
        or (expected_identity is not None and (status.st_dev, status.st_ino) != expected_identity)
    ):
        raise EvidenceTransactionError("Evidence transaction material changed.")
    return status


def _read_owned_file(
    descriptor: int,
    name: str,
    *,
    maximum: int,
) -> tuple[bytes, os.stat_result]:
    file_descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        file_descriptor = os.open(name, flags, dir_fd=descriptor)
        before = os.fstat(file_descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size < 0
            or before.st_size > maximum
        ):
            raise EvidenceTransactionError("Evidence transaction file ownership is invalid.")
        contents = os.pread(file_descriptor, maximum + 1, 0)
        after = os.fstat(file_descriptor)
        if len(contents) > maximum or status_snapshot(before) != status_snapshot(after):
            raise EvidenceTransactionError("Evidence transaction file changed while read.")
        return contents, after
    except OSError as exc:
        raise EvidenceTransactionError("Evidence transaction file is unavailable.") from exc
    finally:
        if file_descriptor >= 0:
            os.close(file_descriptor)


def _unlink_exact_owned_name(
    descriptor: int,
    name: str,
    *,
    expected_identity: tuple[int, int],
    expected_size: int,
    expected_sha256: str,
) -> None:
    _inspect_name(
        descriptor,
        name,
        expected_size=expected_size,
        expected_sha256=expected_sha256,
        expected_identity=expected_identity,
    )
    os.unlink(name, dir_fd=descriptor)


def _unlink_exact_marker(transaction: EvidenceTransaction) -> None:
    marker_bytes = _marker_bytes(
        transaction_id=transaction.transaction_id,
        state=transaction.state,
        entries=transaction.entries,
    )
    _inspect_marker(
        transaction.directory_descriptor,
        MARKER_NAME,
        expected_identity=transaction.marker_identity,
        expected_contents=marker_bytes,
    )
    os.unlink(MARKER_NAME, dir_fd=transaction.directory_descriptor)


def _unlink_exact_marker_name(
    descriptor: int,
    name: str,
    *,
    identity: tuple[int, int],
) -> None:
    contents = _read_owned_file(descriptor, name, maximum=MAX_MARKER_BYTES)[0]
    _inspect_marker(
        descriptor,
        name,
        expected_identity=identity,
        expected_contents=contents,
    )
    os.unlink(name, dir_fd=descriptor)


def _unlink_if_identity(descriptor: int, name: str, identity: tuple[int, int]) -> None:
    try:
        status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
        if (status.st_dev, status.st_ino) == identity:
            os.unlink(name, dir_fd=descriptor)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _require_marker_current(transaction: EvidenceTransaction) -> None:
    contents = _marker_bytes(
        transaction_id=transaction.transaction_id,
        state=transaction.state,
        entries=transaction.entries,
    )
    _inspect_marker(
        transaction.directory_descriptor,
        MARKER_NAME,
        expected_identity=transaction.marker_identity,
        expected_contents=contents,
    )


def _require_marker_free(descriptor: int, transaction_id: str) -> None:
    for name in (MARKER_NAME, _next_marker_name(transaction_id)):
        if _optional_lstat(descriptor, name) is not None:
            raise EvidenceTransactionError("Evidence transaction marker was not removed.")
    for gate_id in PUBLISHED_GATE_IDS:
        if _optional_lstat(descriptor, _stage_name(transaction_id, gate_id)) is not None:
            raise EvidenceTransactionError("Evidence transaction stage was not removed.")


def _require_no_orphan_protocol_names(descriptor: int) -> None:
    try:
        names = os.listdir(descriptor)
    except OSError as exc:
        raise EvidenceTransactionError("Evidence directory inventory is unavailable.") from exc
    if any(
        name.startswith(".four-role-evidence-")
        or name.startswith(".four-role-acceptance-transaction.next-")
        for name in names
    ):
        raise EvidenceTransactionError("Evidence directory has an orphan transaction artifact.")


def _open_private_directory(path: Path) -> tuple[Path, int]:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        root = expanded.resolve(strict=True)
    except OSError as exc:
        raise EvidenceTransactionError("Acceptance evidence directory is unavailable.") from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or root != expanded.absolute()
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise EvidenceTransactionError("Acceptance evidence directory is not private.")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(root, flags)
    except OSError as exc:
        raise EvidenceTransactionError("Acceptance evidence directory is unavailable.") from exc
    try:
        opened = os.fstat(descriptor)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise EvidenceTransactionError("Acceptance evidence directory changed.")
    except BaseException:
        os.close(descriptor)
        raise
    return root, descriptor


def _lock_directory(descriptor: int) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN}:
            raise EvidenceTransactionError("Another evidence transaction is active.") from exc
        raise EvidenceTransactionError("Evidence directory lock is unavailable.") from exc


def _require_directory_current(root: Path, descriptor: int) -> None:
    try:
        named = root.lstat()
        opened = os.fstat(descriptor)
    except OSError as exc:
        raise EvidenceTransactionError("Acceptance evidence directory changed.") from exc
    if (
        (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
        or not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.getuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise EvidenceTransactionError("Acceptance evidence directory changed.")


def _require_open_private_directory(descriptor: int) -> None:
    try:
        opened = os.fstat(descriptor)
    except OSError as exc:
        raise EvidenceTransactionError("Acceptance evidence directory changed.") from exc
    if (
        not stat.S_ISDIR(opened.st_mode)
        or opened.st_uid != os.getuid()
        or stat.S_IMODE(opened.st_mode) != 0o700
    ):
        raise EvidenceTransactionError("Acceptance evidence directory changed.")


def _optional_lstat(descriptor: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise EvidenceTransactionError("Evidence transaction name is unavailable.") from exc


def _close_transaction(transaction: EvidenceTransaction) -> None:
    if transaction._closed:
        return
    transaction._closed = True
    os.close(transaction.directory_descriptor)
