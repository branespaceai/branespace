"""Authenticated Python startup and installed-package closure for release gates."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import stat
import struct
import sys
import unicodedata
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.python_wheel import (
    QUALIFIED_PIP_VERSION,
    QUALIFIED_PIP_WHEEL_FILENAME,
    QUALIFIED_PIP_WHEEL_SHA256,
    LockedWheel,
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
    locked_wheel_scripts,
    validate_locked_wheelhouse_current,
)
from tools.release_foundation.python_wheel import (
    canonical_distribution_name as _canonical_distribution_name,
)
from tools.release_foundation.python_wheel import (
    canonical_locked_wheels as _canonical_locked_wheels,
)
from tools.release_foundation.python_wheel import (
    distribution_identity_bytes as _distribution_identity_bytes,
)
from tools.release_foundation.python_wheel import (
    record_rows_bytes as _record_rows_bytes,
)
from tools.release_foundation.python_wheel import (
    validate_locked_wheel_payloads as _validate_locked_wheel_payloads,
)

_MAX_FILES = 16_384
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_RECORD_BYTES = 16 * 1024 * 1024
_MAX_INVENTORY_PATH_BYTES = 512 * 1024
_STARTUP_MODULES = ("sitecustomize", "usercustomize")
_EntryIdentity = tuple[int, int, int, int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class _RecordClaim:
    distribution: str
    record_path: str
    digest: str
    size: str


def require_isolated_release_interpreter(*, context: str) -> None:
    """Require the no-site, isolated, no-bytecode interpreter release boundary."""

    if sys.flags.isolated != 1 or sys.flags.no_site != 1 or sys.flags.dont_write_bytecode != 1:
        raise ReleaseValidationError(f"{context} requires an interpreter launched with -I -S -B")


def validate_locked_pth_policy(
    *,
    expected_packages: Mapping[str, str],
    locked_wheels: Mapping[str, LockedWheel],
) -> frozenset[str]:
    """Admit only the exact locked setuptools development ``.pth`` payload."""

    inventory: dict[str, str] = {}
    for distribution, wheel in locked_wheels.items():
        if not isinstance(wheel, LockedWheel):
            raise ReleaseValidationError("locked wheel inventory is invalid")
        try:
            with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
                names = tuple(archive.namelist())
        except (ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
            raise ReleaseValidationError("locked wheel inventory is invalid") from exc
        for name in names:
            installed: str | None = None
            if "/" not in name and name.endswith(".pth"):
                installed = name
            elif ".data/" in name:
                _prefix, separator, data_path = name.partition(".data/")
                category, nested_separator, relative = data_path.partition("/")
                if (
                    separator
                    and nested_separator
                    and category in {"purelib", "platlib"}
                    and "/" not in relative
                    and relative.endswith(".pth")
                ):
                    installed = relative
            if installed is not None:
                if installed in inventory:
                    raise ReleaseValidationError("locked active .pth inventory is ambiguous")
                inventory[installed] = distribution
    if "setuptools" in expected_packages:
        if inventory != {"distutils-precedence.pth": "setuptools"}:
            raise ReleaseValidationError("development locked .pth policy is invalid")
        return frozenset(inventory)
    if inventory:
        raise ReleaseValidationError("server locked .pth policy is invalid")
    return frozenset()


def validate_site_packages_inventory(
    site_packages: Path,
    *,
    expected_packages: Mapping[str, str],
    locked_wheels: Mapping[str, LockedWheel],
    allowed_locked_pth: frozenset[str] = frozenset(),
) -> None:
    """Validate one exact, RECORD-authenticated site-packages filesystem closure."""

    root = _canonical_directory(site_packages)
    expected = _canonical_expected_packages(expected_packages)
    wheels = _canonical_locked_wheels(locked_wheels, expected=expected)
    files, directories, initial_snapshot = _scan_site_packages(root)
    _reject_startup_customizations(files=files, directories=directories)

    dist_info_directories = sorted(
        relative
        for relative in directories
        if relative.endswith(".dist-info") and "/" not in relative
    )
    if not dist_info_directories:
        raise ReleaseValidationError("site-packages distribution inventory is invalid")
    if any(
        part.endswith((".egg-info", ".egg-link"))
        for relative in (*files, *directories)
        for part in PurePosixPath(relative).parts
    ):
        raise ReleaseValidationError("site-packages contains a legacy distribution record")

    installed: dict[str, str] = {}
    installed_dist_info: dict[str, str] = {}
    claims: dict[str, _RecordClaim] = {}
    for dist_info in dist_info_directories:
        metadata_path = f"{dist_info}/METADATA"
        record_path = f"{dist_info}/RECORD"
        if metadata_path not in files or record_path not in files:
            raise ReleaseValidationError("installed distribution metadata is incomplete")
        name, version = _distribution_identity(root / metadata_path)
        canonical_name = _canonical_distribution_name(name)
        if canonical_name in installed:
            raise ReleaseValidationError("installed distribution inventory is ambiguous")
        installed[canonical_name] = version
        installed_dist_info[canonical_name] = dist_info

        local_claims: set[str] = set()
        for path, digest, size in _record_rows(root / record_path):
            site_relative = _site_relative_record_path(root, path)
            if site_relative is None:
                continue
            if site_relative in local_claims or site_relative in claims:
                raise ReleaseValidationError("installed RECORD ownership is ambiguous")
            if site_relative not in files:
                raise ReleaseValidationError("installed RECORD names a missing payload")
            local_claims.add(site_relative)
            claims[site_relative] = _RecordClaim(
                distribution=canonical_name,
                record_path=record_path,
                digest=digest,
                size=size,
            )
        own_record = claims.get(record_path)
        if own_record is None or own_record.distribution != canonical_name:
            raise ReleaseValidationError("installed RECORD does not own itself")

    if installed != expected:
        raise ReleaseValidationError("installed distribution closure does not match the lock")
    if set(files) != set(claims):
        raise ReleaseValidationError("site-packages contains an undeclared file")
    expected_directories = _parent_directories(files)
    if directories != expected_directories:
        raise ReleaseValidationError("site-packages contains an undeclared directory")

    for relative, path in sorted(files.items()):
        claim = claims[relative]
        _validate_record_payload(path, relative=relative, claim=claim)
    if type(allowed_locked_pth) is not frozenset or any(
        type(name) is not str
        or not name.endswith(".pth")
        or "/" in name
        or "\\" in name
        or not name
        for name in allowed_locked_pth
    ):
        raise ReleaseValidationError("site-packages .pth policy is invalid")
    _validate_pth_files(files, allowed=allowed_locked_pth)
    _validate_locked_wheel_payloads(
        root,
        files=files,
        claims=claims,
        dist_info=installed_dist_info,
        wheels=wheels,
    )
    _validate_pyc_files(root, files=files, claims=claims)
    final_files, final_directories, final_snapshot = _scan_site_packages(root)
    if (
        set(final_files) != set(files)
        or final_directories != directories
        or final_snapshot != initial_snapshot
    ):
        raise ReleaseValidationError("site-packages changed during validation")


def _canonical_directory(path: Path) -> Path:
    if not path.is_absolute() or path.is_symlink():
        raise ReleaseValidationError("site-packages path is invalid")
    try:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
    except OSError as exc:
        raise ReleaseValidationError("site-packages is unavailable") from exc
    if resolved != path or not stat.S_ISDIR(status.st_mode):
        raise ReleaseValidationError("site-packages path is not canonical")
    return resolved


def _canonical_expected_packages(value: Mapping[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    try:
        items = tuple(value.items())
    except (AttributeError, RuntimeError) as exc:
        raise ReleaseValidationError("expected distribution inventory is invalid") from exc
    if not items:
        raise ReleaseValidationError("expected distribution inventory is empty")
    for raw_name, version in items:
        name = _canonical_distribution_name(raw_name)
        if type(version) is not str or not version or version != version.strip() or name in result:
            raise ReleaseValidationError("expected distribution inventory is invalid")
        result[name] = version
    return result


def _scan_site_packages(
    root: Path,
) -> tuple[dict[str, Path], set[str], dict[str, _EntryIdentity]]:
    files: dict[str, Path] = {}
    directories: set[str] = set()
    snapshots: dict[str, _EntryIdentity] = {}
    pending: list[tuple[int, Path, PurePosixPath]] = []
    normalized_paths: set[str] = set()
    path_bytes = 0
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        root_descriptor = os.open(root, flags)
        root_status = os.fstat(root_descriptor)
        _validate_entry_authority(root_status, is_file=False)
        snapshots[""] = _entry_identity(root_status)
        pending.append((root_descriptor, root, PurePosixPath()))
        while pending:
            descriptor, directory, relative_parent = pending.pop()
            try:
                directory_key = relative_parent.as_posix()
                if directory_key == ".":
                    directory_key = ""
                expected_identity = snapshots[directory_key]
                current_identity, children = _stable_directory_inventory(descriptor)
                if current_identity != expected_identity:
                    raise ReleaseValidationError("site-packages changed during enumeration")
                for name, status in children:
                    if not name or name in {".", ".."} or "/" in name or "\\" in name:
                        raise ReleaseValidationError("site-packages entry name is invalid")
                    relative_path = relative_parent / name
                    relative = relative_path.as_posix()
                    normalized = unicodedata.normalize("NFC", relative).casefold()
                    if (
                        relative != unicodedata.normalize("NFC", relative)
                        or normalized in normalized_paths
                    ):
                        raise ReleaseValidationError("site-packages path identity is ambiguous")
                    normalized_paths.add(normalized)
                    path_bytes += len(relative.encode("utf-8"))
                    if path_bytes > _MAX_INVENTORY_PATH_BYTES:
                        raise ReleaseValidationError(
                            "site-packages path inventory exceeds its bound"
                        )
                    if stat.S_ISLNK(status.st_mode):
                        raise ReleaseValidationError("site-packages contains a symbolic link")
                    path = directory / name
                    if stat.S_ISDIR(status.st_mode):
                        _validate_entry_authority(status, is_file=False)
                        child_descriptor = os.open(name, flags, dir_fd=descriptor)
                        child_status = os.fstat(child_descriptor)
                        if _entry_identity(child_status) != _entry_identity(status):
                            os.close(child_descriptor)
                            raise ReleaseValidationError("site-packages changed during enumeration")
                        directories.add(relative)
                        snapshots[relative] = _entry_identity(status)
                        pending.append((child_descriptor, path, relative_path))
                    elif stat.S_ISREG(status.st_mode):
                        _validate_entry_authority(status, is_file=True)
                        files[relative] = path
                        snapshots[relative] = _entry_identity(status)
                    else:
                        raise ReleaseValidationError("site-packages contains a special file")
                    if len(files) + len(directories) > _MAX_FILES:
                        raise ReleaseValidationError("site-packages inventory exceeds its bound")
                if _entry_identity(os.fstat(descriptor)) != expected_identity:
                    raise ReleaseValidationError("site-packages changed during enumeration")
            finally:
                os.close(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("site-packages inventory could not be read") from exc
    finally:
        for descriptor, _directory, _relative in pending:
            os.close(descriptor)
    if not files:
        raise ReleaseValidationError("site-packages inventory is empty")
    try:
        for relative, identity in snapshots.items():
            path = root if not relative else root.joinpath(*PurePosixPath(relative).parts)
            if _entry_identity(path.lstat()) != identity:
                raise ReleaseValidationError("site-packages changed during enumeration")
    except OSError as exc:
        raise ReleaseValidationError("site-packages changed during enumeration") from exc
    return files, directories, snapshots


def _stable_directory_inventory(
    descriptor: int,
) -> tuple[_EntryIdentity, tuple[tuple[str, os.stat_result], ...]]:
    expected = _entry_identity(os.fstat(descriptor))
    inventories: list[tuple[tuple[str, _EntryIdentity], ...]] = []
    statuses: tuple[tuple[str, os.stat_result], ...] = ()
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    for _attempt in range(2):
        listing_descriptor = os.open(".", flags, dir_fd=descriptor)
        try:
            if _entry_identity(os.fstat(listing_descriptor)) != expected:
                raise ReleaseValidationError("site-packages changed during enumeration")
            with os.scandir(listing_descriptor) as iterator:
                names = tuple(sorted(entry.name for entry in iterator))
            if _entry_identity(os.fstat(listing_descriptor)) != expected:
                raise ReleaseValidationError("site-packages changed during enumeration")
        finally:
            os.close(listing_descriptor)
        statuses = tuple(
            (
                name,
                os.stat(name, dir_fd=descriptor, follow_symlinks=False),
            )
            for name in names
        )
        if _entry_identity(os.fstat(descriptor)) != expected:
            raise ReleaseValidationError("site-packages changed during enumeration")
        inventories.append(tuple((name, _entry_identity(status)) for name, status in statuses))
    if inventories[0] != inventories[1]:
        raise ReleaseValidationError("site-packages changed during enumeration")
    return expected, statuses


def _validate_entry_authority(status: os.stat_result, *, is_file: bool) -> None:
    mode = stat.S_IMODE(status.st_mode)
    owner_permissions = mode & 0o700
    execute_permissions = mode & 0o111
    if (
        status.st_uid != os.geteuid()
        or mode & 0o7022
        or (is_file and owner_permissions & 0o600 != 0o600)
        or (is_file and execute_permissions and not execute_permissions & 0o100)
        or (not is_file and owner_permissions != 0o700)
        or (is_file and status.st_nlink != 1)
        or (not is_file and status.st_nlink < 1)
    ):
        raise ReleaseValidationError("site-packages entry has an unsafe filesystem identity")


def _entry_identity(status: os.stat_result) -> _EntryIdentity:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _reject_startup_customizations(
    *,
    files: Mapping[str, Path],
    directories: set[str],
) -> None:
    for relative in (*files, *directories):
        first = unicodedata.normalize("NFC", PurePosixPath(relative).parts[0]).casefold()
        if any(first == name or first.startswith(f"{name}.") for name in _STARTUP_MODULES):
            raise ReleaseValidationError("site-packages contains a startup customization")


def _distribution_identity(path: Path) -> tuple[str, str]:
    contents, _status = _read_regular_file(path, maximum=_MAX_FILE_BYTES)
    return _distribution_identity_bytes(contents)


def _record_rows(path: Path) -> tuple[tuple[str, str, str], ...]:
    contents, _status = _read_regular_file(path, maximum=_MAX_RECORD_BYTES)
    return _record_rows_bytes(contents)


def _site_relative_record_path(root: Path, value: str) -> str | None:
    if not value or "\\" in value or "\x00" in value or value.startswith("/"):
        raise ReleaseValidationError("installed RECORD path is invalid")
    parts = value.split("/")
    if any(not part or part == "." for part in parts):
        raise ReleaseValidationError("installed RECORD path is invalid")
    if ".." not in parts:
        return PurePosixPath(*parts).as_posix()
    first_payload = next((index for index, part in enumerate(parts) if part != ".."), len(parts))
    if first_payload == 0 or ".." in parts[first_payload:]:
        raise ReleaseValidationError("installed RECORD path is invalid")
    candidate = root.joinpath(*parts).resolve(strict=False)
    if candidate.is_relative_to(root):
        raise ReleaseValidationError("installed RECORD aliases a site-packages path")
    return None


def _parent_directories(files: Mapping[str, Path]) -> set[str]:
    result: set[str] = set()
    for relative in files:
        parent = PurePosixPath(relative).parent
        while parent != PurePosixPath("."):
            result.add(parent.as_posix())
            parent = parent.parent
    return result


def _validate_record_payload(path: Path, *, relative: str, claim: _RecordClaim) -> None:
    is_record = relative == claim.record_path
    is_pyc = relative.endswith(".pyc")
    if is_record:
        if claim.digest or claim.size:
            raise ReleaseValidationError("installed RECORD must not authenticate itself")
        return
    if not claim.digest and not claim.size and is_pyc:
        return
    if not claim.digest or not re.fullmatch(r"0|[1-9][0-9]*", claim.size):
        raise ReleaseValidationError("installed RECORD payload authentication is incomplete")
    contents, _status = _read_regular_file(path, maximum=_MAX_FILE_BYTES)
    encoded = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
    if claim.digest != f"sha256={encoded.decode('ascii')}" or claim.size != str(len(contents)):
        raise ReleaseValidationError("installed RECORD payload is not current")


def _validate_pth_files(
    files: Mapping[str, Path],
    *,
    allowed: frozenset[str],
) -> None:
    found = frozenset(
        relative for relative in files if "/" not in relative and relative.endswith(".pth")
    )
    if found != allowed:
        raise ReleaseValidationError("site-packages contains an unapproved .pth file")


def _validate_pyc_files(
    root: Path,
    *,
    files: Mapping[str, Path],
    claims: Mapping[str, _RecordClaim],
) -> None:
    pyc_paths: list[str] = []
    for relative, path in files.items():
        if not relative.endswith(".pyc"):
            continue
        pyc_paths.append(relative)
        try:
            source = Path(importlib.util.source_from_cache(str(path)))
        except (ValueError, NotImplementedError) as exc:
            raise ReleaseValidationError("site-packages contains an unexpected pyc file") from exc
        if not source.is_relative_to(root):
            raise ReleaseValidationError("site-packages contains an unexpected pyc file")
        source_relative = source.relative_to(root).as_posix()
        if (
            source_relative not in files
            or source.suffix != ".py"
            or claims[source_relative].distribution != claims[relative].distribution
        ):
            raise ReleaseValidationError("site-packages contains an unexpected pyc file")
        _pyc_optimization(source=source, pyc=path)
        source_contents, source_status = _read_regular_file(source, maximum=_MAX_FILE_BYTES)
        pyc_contents, _pyc_status = _read_regular_file(path, maximum=_MAX_RECORD_BYTES)
        try:
            header = struct.pack(
                "<4sIII",
                importlib.util.MAGIC_NUMBER,
                0,
                int(source_status.st_mtime) & 0xFFFFFFFF,
                len(source_contents) & 0xFFFFFFFF,
            )
        except (OverflowError, ValueError) as exc:
            raise ReleaseValidationError("installed pyc source is invalid") from exc
        if pyc_contents[:16] != header:
            raise ReleaseValidationError("installed pyc payload is not current")
    if pyc_paths:
        _validate_pyc_code_objects(root, pyc_paths=tuple(sorted(pyc_paths)))


def _validate_pyc_code_objects(root: Path, *, pyc_paths: tuple[str, ...]) -> None:
    script = r"""
import importlib.util
import json
import marshal
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve(strict=True)
raw = sys.stdin.buffer.read(1024 * 1024 + 1)
paths = json.loads(raw)
if type(paths) is not list or len(raw) > 1024 * 1024:
    raise SystemExit(80)
for relative in paths:
    if type(relative) is not str or not relative.endswith(".pyc"):
        raise SystemExit(80)
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise SystemExit(80)
    pyc = root.joinpath(*parts)
    source = Path(importlib.util.source_from_cache(str(pyc)))
    matches = [
        level
        for label, level in (("", 0), ("1", 1), ("2", 2))
        if Path(importlib.util.cache_from_source(str(source), optimization=label)) == pyc
    ]
    if len(matches) != 1:
        raise SystemExit(81)
    contents = pyc.read_bytes()
    expected = compile(
        source.read_bytes(),
        str(source),
        "exec",
        dont_inherit=True,
        optimize=matches[0],
    )
    if marshal.loads(contents[16:]) != expected:
        raise SystemExit(82)
"""
    input_bytes = json.dumps(
        pyc_paths,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    completed = run_captured_process_result(
        [sys.executable, "-I", "-S", "-B", "-c", script, str(root)],
        cwd=root,
        environment={
            "LANG": "C",
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        input_bytes=input_bytes,
        timeout_seconds=120,
        label="installed pyc validation",
        maximum_stdout_bytes=1024,
        maximum_stderr_bytes=1024,
    )
    if completed.returncode != 0:
        raise ReleaseValidationError("installed pyc payload is not current")


def _pyc_optimization(*, source: Path, pyc: Path) -> int:
    for label, level in (("", 0), ("1", 1), ("2", 2)):
        if Path(importlib.util.cache_from_source(str(source), optimization=label)) == pyc:
            return level
    raise ReleaseValidationError("site-packages contains an unexpected pyc file")


def _read_regular_file(path: Path, *, maximum: int) -> tuple[bytes, os.stat_result]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ReleaseValidationError("installed payload could not be opened") from exc
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size < 0 or before.st_size > maximum:
            raise ReleaseValidationError("installed payload has an invalid size")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise ReleaseValidationError("installed payload changed while being read")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ReleaseValidationError("installed payload changed while being read")
        after = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("installed payload could not be read") from exc
    finally:
        os.close(descriptor)
    try:
        current = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError("installed payload changed while being read") from exc
    before_identity = _entry_identity(before)
    after_identity = _entry_identity(after)
    current_identity = _entry_identity(current)
    if before_identity != after_identity or after_identity != current_identity:
        raise ReleaseValidationError("installed payload changed while being read")
    return b"".join(chunks), after


__all__ = [
    "QUALIFIED_PIP_VERSION",
    "QUALIFIED_PIP_WHEEL_FILENAME",
    "QUALIFIED_PIP_WHEEL_SHA256",
    "LockedWheel",
    "LockedWheelhouseSnapshot",
    "inspect_locked_wheelhouse",
    "locked_wheel_scripts",
    "require_isolated_release_interpreter",
    "validate_locked_wheelhouse_current",
    "validate_locked_pth_policy",
    "validate_site_packages_inventory",
]
