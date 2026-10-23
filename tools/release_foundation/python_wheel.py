"""Exact locked-wheel archives and immutable private wheelhouse snapshots."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import stat
import tomllib
import unicodedata
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Protocol

from tools.release_foundation.errors import ReleaseValidationError

_MAX_FILES = 16_384
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_RECORD_BYTES = 16 * 1024 * 1024
_SCRIPT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,127})")
_EntryIdentity = tuple[int, int, int, int, int, int, int, int]
QUALIFIED_PIP_WHEEL_FILENAME = "pip-26.1.1-py3-none-any.whl"
QUALIFIED_PIP_WHEEL_SHA256 = "99cb1c2899893b075ff56e4ed0af55669a955b49ad7fb8d8603ecdaf4ed653fb"
QUALIFIED_PIP_VERSION = "26.1.1"


class _RecordClaim(Protocol):
    distribution: str


@dataclass(frozen=True, slots=True)
class LockedWheel:
    """One exact wheel archive admitted by a qualified dependency/artifact lock."""

    filename: str
    version: str
    sha256: str
    contents: bytes = field(repr=False)
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class LockedWheelhouseSnapshot(Mapping[str, LockedWheel]):
    """Immutable wheel bytes plus the filesystem identity they were read from."""

    root: Path
    root_identity: _EntryIdentity
    file_identities: tuple[tuple[str, _EntryIdentity], ...]
    _wheels: tuple[tuple[str, LockedWheel], ...] = field(repr=False)

    def __getitem__(self, key: str) -> LockedWheel:
        for name, wheel in self._wheels:
            if name == key:
                return wheel
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return (name for name, _wheel in self._wheels)

    def __len__(self) -> int:
        return len(self._wheels)


def inspect_locked_wheelhouse(
    wheelhouse: Path,
    dependency_lock_bytes: bytes,
    *,
    include_bundled_pip: bool = True,
) -> LockedWheelhouseSnapshot:
    """Capture exact lock-selected bytes from one stable private wheelhouse."""

    coordinates = _locked_coordinates(
        dependency_lock_bytes,
        include_bundled_pip=include_bundled_pip,
    )
    root = _canonical_private_wheelhouse(wheelhouse)
    descriptor = _open_directory(root, label="dependency wheelhouse")
    try:
        root_identity, identities = _stable_wheelhouse_inventory(descriptor)
        expected_filenames = {coordinate[1] for coordinate in coordinates.values()}
        if set(identities) != expected_filenames:
            raise ReleaseValidationError("dependency wheelhouse inventory is invalid")
        by_filename = {
            coordinate[1]: (name, coordinate) for name, coordinate in coordinates.items()
        }
        wheels: dict[str, LockedWheel] = {}
        for filename in sorted(identities):
            contents, identity = _read_regular_at(
                descriptor,
                filename,
                maximum=_MAX_FILE_BYTES,
            )
            if identity != identities[filename]:
                raise ReleaseValidationError("dependency wheelhouse changed while being read")
            name, (version, _filename, digest, source_url) = by_filename[filename]
            if hashlib.sha256(contents).hexdigest() != digest:
                raise ReleaseValidationError(
                    "dependency wheelhouse archive does not match the lock"
                )
            wheels[name] = LockedWheel(
                filename=filename,
                version=version,
                sha256=digest,
                contents=contents,
                source_url=source_url or None,
            )
        terminal_root, terminal_identities = _stable_wheelhouse_inventory(descriptor)
        if terminal_root != root_identity or terminal_identities != identities:
            raise ReleaseValidationError("dependency wheelhouse changed while being read")
    finally:
        os.close(descriptor)
    return LockedWheelhouseSnapshot(
        root=root,
        root_identity=root_identity,
        file_identities=tuple(sorted(identities.items())),
        _wheels=tuple(sorted(wheels.items())),
    )


def validate_locked_wheelhouse_current(snapshot: LockedWheelhouseSnapshot) -> None:
    """Prove a wheelhouse still contains the exact bytes captured in ``snapshot``."""

    if type(snapshot) is not LockedWheelhouseSnapshot:
        raise ReleaseValidationError("dependency wheelhouse snapshot is invalid")
    root = _canonical_private_wheelhouse(snapshot.root)
    descriptor = _open_directory(root, label="dependency wheelhouse")
    try:
        root_identity, identities = _stable_wheelhouse_inventory(descriptor)
        expected_identities = dict(snapshot.file_identities)
        if (
            root_identity != snapshot.root_identity
            or identities != expected_identities
            or set(identities) != {wheel.filename for wheel in snapshot.values()}
        ):
            raise ReleaseValidationError("dependency wheelhouse is no longer current")
        by_filename = {wheel.filename: wheel for wheel in snapshot.values()}
        for filename in sorted(identities):
            contents, identity = _read_regular_at(
                descriptor,
                filename,
                maximum=_MAX_FILE_BYTES,
            )
            wheel = by_filename[filename]
            if (
                identity != identities[filename]
                or contents != wheel.contents
                or hashlib.sha256(contents).hexdigest() != wheel.sha256
            ):
                raise ReleaseValidationError("dependency wheelhouse is no longer current")
        terminal_root, terminal_identities = _stable_wheelhouse_inventory(descriptor)
        if terminal_root != root_identity or terminal_identities != identities:
            raise ReleaseValidationError("dependency wheelhouse is no longer current")
    finally:
        os.close(descriptor)


def canonical_locked_wheels(
    value: Mapping[str, LockedWheel],
    *,
    expected: Mapping[str, str],
) -> dict[str, LockedWheel]:
    """Validate an in-memory wheel mapping against an expected distribution closure."""

    result: dict[str, LockedWheel] = {}
    try:
        items = tuple(value.items())
    except (AttributeError, RuntimeError) as exc:
        raise ReleaseValidationError("locked wheel inventory is invalid") from exc
    for raw_name, wheel in items:
        name = canonical_distribution_name(raw_name)
        if (
            type(wheel) is not LockedWheel
            or type(wheel.filename) is not str
            or not wheel.filename
            or wheel.filename != Path(wheel.filename).name
            or "\\" in wheel.filename
            or not wheel.filename.endswith(".whl")
            or type(wheel.version) is not str
            or wheel.version != expected.get(name)
            or type(wheel.sha256) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", wheel.sha256)
            or type(wheel.contents) is not bytes
            or not 0 < len(wheel.contents) <= _MAX_FILE_BYTES
            or (
                wheel.source_url is not None
                and (type(wheel.source_url) is not str or not wheel.source_url)
            )
            or name in result
        ):
            raise ReleaseValidationError("locked wheel inventory is invalid")
        if hashlib.sha256(wheel.contents).hexdigest() != wheel.sha256:
            raise ReleaseValidationError("locked wheel bytes do not match their digest")
        result[name] = wheel
    if set(result) != set(expected):
        raise ReleaseValidationError("locked wheel closure does not match the lock")
    return result


def locked_wheel_scripts(wheel: LockedWheel) -> Mapping[str, bytes]:
    """Return immutable, RECORD-authenticated direct regular-0755 scripts."""

    if (
        type(wheel) is not LockedWheel
        or type(wheel.version) is not str
        or not wheel.version
        or wheel.version != wheel.version.strip()
    ):
        raise ReleaseValidationError("locked wheel is invalid")
    canonical_locked_wheels(
        {"locked-wheel": wheel},
        expected={"locked-wheel": wheel.version},
    )
    _dist_info, _payloads, scripts = _locked_wheel_payloads(
        wheel,
        distribution=None,
    )
    return MappingProxyType(dict(sorted(scripts.items())))


def locked_wheel_payloads(
    wheel: LockedWheel, *, distribution: str
) -> tuple[str, Mapping[str, bytes]]:
    """Expose the existing RECORD-verified library layout for native builders."""
    canonical_locked_wheels({distribution: wheel}, expected={distribution: wheel.version})
    dist_info, payloads, scripts = _locked_wheel_payloads(wheel, distribution=distribution)
    if scripts:
        raise ReleaseValidationError("desktop wheels must not contain standalone script payloads")
    return dist_info, MappingProxyType(payloads)


def validate_locked_wheel_payloads(
    root: Path,
    *,
    files: Mapping[str, Path],
    claims: Mapping[str, _RecordClaim],
    dist_info: Mapping[str, str],
    wheels: Mapping[str, LockedWheel],
) -> None:
    """Bind every installed distribution payload to its locked wheel bytes."""

    for distribution, wheel in sorted(wheels.items()):
        wheel_dist_info, payloads, _scripts = _locked_wheel_payloads(
            wheel,
            distribution=distribution,
        )
        if dist_info[distribution] != wheel_dist_info:
            raise ReleaseValidationError("installed dist-info does not match the locked wheel")
        for relative, expected_contents in payloads.items():
            claim = claims.get(relative)
            if claim is None or claim.distribution != distribution:
                raise ReleaseValidationError("locked wheel payload is not installed exactly")
            actual = _read_regular_file(files[relative], maximum=_MAX_FILE_BYTES)
            if actual != expected_contents:
                raise ReleaseValidationError("installed payload does not match the locked wheel")

        owned = {
            relative for relative, claim in claims.items() if claim.distribution == distribution
        }
        extras = owned - set(payloads)
        record_path = f"{wheel_dist_info}/RECORD"
        if record_path not in extras:
            raise ReleaseValidationError("installed wheel RECORD ownership is invalid")
        for relative in extras:
            if relative == record_path or relative.endswith(".pyc"):
                continue
            contents = _read_regular_file(files[relative], maximum=_MAX_FILE_BYTES)
            if relative == f"{wheel_dist_info}/INSTALLER" and contents == b"pip\n":
                continue
            if relative == f"{wheel_dist_info}/REQUESTED" and contents == b"":
                continue
            if relative == f"{wheel_dist_info}/direct_url.json":
                _validate_direct_url(contents, wheel=wheel)
                continue
            raise ReleaseValidationError("installed distribution has a non-wheel payload")


def distribution_identity_bytes(contents: bytes) -> tuple[str, str]:
    try:
        metadata = BytesParser(policy=policy.compat32).parsebytes(contents)
    except (TypeError, ValueError) as exc:
        raise ReleaseValidationError("installed distribution metadata is invalid") from exc
    names = metadata.get_all("Name", [])
    versions = metadata.get_all("Version", [])
    if metadata.defects or len(names) != 1 or len(versions) != 1:
        raise ReleaseValidationError("installed distribution metadata is invalid")
    name = names[0]
    version = versions[0]
    if (
        type(name) is not str
        or type(version) is not str
        or not version
        or version != version.strip()
    ):
        raise ReleaseValidationError("installed distribution metadata is invalid")
    return name, version


def record_rows_bytes(contents: bytes) -> tuple[tuple[str, str, str], ...]:
    try:
        text = contents.decode("utf-8")
        rows = tuple(csv.reader(io.StringIO(text, newline=""), strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise ReleaseValidationError("installed RECORD is malformed") from exc
    if not rows or len(rows) > _MAX_FILES or any(len(row) != 3 for row in rows):
        raise ReleaseValidationError("installed RECORD is malformed")
    seen: set[str] = set()
    result: list[tuple[str, str, str]] = []
    for raw_path, digest, size in rows:
        if raw_path in seen:
            raise ReleaseValidationError("installed RECORD contains a duplicate path")
        seen.add(raw_path)
        result.append((raw_path, digest, size))
    return tuple(result)


def canonical_distribution_name(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ReleaseValidationError("distribution name is invalid")
    normalized = re.sub(r"[-_.]+", "-", value).lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized):
        raise ReleaseValidationError("distribution name is invalid")
    return normalized


def _locked_coordinates(
    dependency_lock_bytes: bytes,
    *,
    include_bundled_pip: bool,
) -> dict[str, tuple[str, str, str, str]]:
    if type(dependency_lock_bytes) is not bytes or not dependency_lock_bytes:
        raise ReleaseValidationError("dependency lock bytes are invalid")
    if type(include_bundled_pip) is not bool:
        raise ReleaseValidationError("wheelhouse pip policy is invalid")
    try:
        decoded = tomllib.loads(dependency_lock_bytes.decode("utf-8"))
    except (UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseValidationError("dependency lock is invalid") from exc
    packages = decoded.get("packages")
    if decoded.get("lock-version") != "1.0" or type(packages) is not list or not packages:
        raise ReleaseValidationError("dependency lock is invalid")

    coordinates: dict[str, tuple[str, str, str, str]] = {}
    filenames: set[str] = set()
    for raw_package in packages:
        if type(raw_package) is not dict or set(raw_package) != {"name", "version", "wheels"}:
            raise ReleaseValidationError("dependency lock package is invalid")
        name = canonical_distribution_name(raw_package.get("name"))
        version = raw_package.get("version")
        wheels = raw_package.get("wheels")
        if (
            type(version) is not str
            or not version
            or version != version.strip()
            or type(wheels) is not list
            or len(wheels) != 1
            or name in coordinates
        ):
            raise ReleaseValidationError("dependency lock package is invalid")
        raw_wheel = wheels[0]
        if type(raw_wheel) is not dict or set(raw_wheel) != {"name", "url", "hashes"}:
            raise ReleaseValidationError("dependency lock wheel is invalid")
        filename = raw_wheel.get("name")
        source_url = raw_wheel.get("url")
        hashes = raw_wheel.get("hashes")
        if (
            type(filename) is not str
            or filename != Path(filename).name
            or "\\" in filename
            or not filename.endswith(".whl")
            or filename in filenames
            or type(source_url) is not str
            or not source_url
            or type(hashes) is not dict
            or set(hashes) != {"sha256"}
            or type(hashes.get("sha256")) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", hashes["sha256"])
        ):
            raise ReleaseValidationError("dependency lock wheel is invalid")
        filenames.add(filename)
        coordinates[name] = (version, filename, hashes["sha256"], source_url)
    if include_bundled_pip:
        if "pip" in coordinates or QUALIFIED_PIP_WHEEL_FILENAME in filenames:
            raise ReleaseValidationError("dependency lock conflicts with qualified pip")
        coordinates["pip"] = (
            QUALIFIED_PIP_VERSION,
            QUALIFIED_PIP_WHEEL_FILENAME,
            QUALIFIED_PIP_WHEEL_SHA256,
            "",
        )
    return coordinates


def _canonical_private_wheelhouse(path: Path) -> Path:
    if not path.is_absolute() or path.is_symlink():
        raise ReleaseValidationError("dependency wheelhouse path is invalid")
    try:
        root = path.resolve(strict=True)
        status = root.lstat()
    except OSError as exc:
        raise ReleaseValidationError("dependency wheelhouse is unavailable") from exc
    if (
        root != path
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError("dependency wheelhouse is not private")
    return root


def _open_directory(path: Path, *, label: str) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        descriptor = os.open(path, flags)
        status = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} could not be opened") from exc
    if not stat.S_ISDIR(status.st_mode):
        os.close(descriptor)
        raise ReleaseValidationError(f"{label} is not a directory")
    return descriptor


def _stable_wheelhouse_inventory(
    descriptor: int,
) -> tuple[_EntryIdentity, dict[str, _EntryIdentity]]:
    try:
        before = os.fstat(descriptor)
        with os.scandir(descriptor) as iterator:
            names = tuple(sorted(entry.name for entry in iterator))
        after_listing = os.fstat(descriptor)
        if _entry_identity(before) != _entry_identity(after_listing):
            raise ReleaseValidationError("dependency wheelhouse changed while being read")
        identities: dict[str, _EntryIdentity] = {}
        normalized: set[str] = set()
        for name in names:
            folded = unicodedata.normalize("NFC", name).casefold()
            if (
                not name
                or name in {".", ".."}
                or "/" in name
                or "\\" in name
                or name != unicodedata.normalize("NFC", name)
                or folded in normalized
            ):
                raise ReleaseValidationError("dependency wheelhouse inventory is invalid")
            normalized.add(folded)
            status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if not stat.S_ISREG(status.st_mode) or stat.S_ISLNK(status.st_mode):
                raise ReleaseValidationError("dependency wheelhouse inventory is invalid")
            _validate_entry_authority(status, is_file=True)
            identities[name] = _entry_identity(status)
        terminal = os.fstat(descriptor)
    except OSError as exc:
        raise ReleaseValidationError("dependency wheelhouse could not be read") from exc
    before_identity = _entry_identity(before)
    if before_identity != _entry_identity(terminal):
        raise ReleaseValidationError("dependency wheelhouse changed while being read")
    return before_identity, identities


def _read_regular_at(
    directory_descriptor: int,
    name: str,
    *,
    maximum: int,
) -> tuple[bytes, _EntryIdentity]:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
        before = os.fstat(descriptor)
        _validate_entry_authority(before, is_file=True)
        if before.st_size < 0 or before.st_size > maximum:
            raise ReleaseValidationError("dependency wheelhouse archive has an invalid size")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise ReleaseValidationError(
                    "dependency wheelhouse archive changed while being read"
                )
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ReleaseValidationError("dependency wheelhouse archive changed while being read")
        after = os.fstat(descriptor)
        named = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise ReleaseValidationError("dependency wheelhouse archive could not be read") from exc
    finally:
        if "descriptor" in locals():
            os.close(descriptor)
    identity = _entry_identity(before)
    if identity != _entry_identity(after) or identity != _entry_identity(named):
        raise ReleaseValidationError("dependency wheelhouse archive changed while being read")
    return b"".join(chunks), identity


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
        raise ReleaseValidationError("filesystem entry has an unsafe identity")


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


def _locked_wheel_payloads(
    wheel: LockedWheel,
    *,
    distribution: str | None,
) -> tuple[str, dict[str, bytes], dict[str, bytes]]:
    try:
        with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
            file_members = _wheel_file_members(archive.infolist())
            record_names = [
                name
                for name in file_members
                if name.endswith(".dist-info/RECORD") and name.count("/") == 1
            ]
            if len(record_names) != 1:
                raise ReleaseValidationError("locked wheel RECORD inventory is invalid")
            record_name = record_names[0]
            wheel_dist_info = record_name.removesuffix("/RECORD")
            metadata_name = f"{wheel_dist_info}/METADATA"
            if metadata_name not in file_members:
                raise ReleaseValidationError("locked wheel metadata is incomplete")
            metadata_identity = distribution_identity_bytes(archive.read(metadata_name))
            metadata_distribution = canonical_distribution_name(metadata_identity[0])
            if metadata_identity[1] != wheel.version or (
                distribution is not None and metadata_distribution != distribution
            ):
                raise ReleaseValidationError("locked wheel identity is invalid")

            rows = record_rows_bytes(archive.read(record_name))
            by_name = {name: (digest, size) for name, digest, size in rows}
            if len(by_name) != len(rows) or set(by_name) != set(file_members):
                raise ReleaseValidationError("locked wheel RECORD inventory is invalid")
            payloads, scripts = _installed_wheel_payloads(
                archive,
                file_members=file_members,
                records=by_name,
                record_name=record_name,
                wheel_dist_info=wheel_dist_info,
            )
            return wheel_dist_info, payloads, scripts
    except (OSError, ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise ReleaseValidationError("locked wheel archive is invalid") from exc


def _wheel_file_members(
    members: list[zipfile.ZipInfo],
) -> dict[str, zipfile.ZipInfo]:
    if not members or len(members) > _MAX_FILES:
        raise ReleaseValidationError("locked wheel inventory is invalid")
    file_members: dict[str, zipfile.ZipInfo] = {}
    normalized: set[str] = set()
    total_size = 0
    for member in members:
        name = member.filename
        stripped = name[:-1] if member.is_dir() and name.endswith("/") else name
        parts = stripped.split("/")
        canonical = unicodedata.normalize("NFC", stripped).casefold()
        file_type = (member.external_attr >> 16) & 0o170000
        if (
            not stripped
            or "\\" in stripped
            or "\x00" in stripped
            or stripped.startswith("/")
            or any(part in {"", ".", ".."} for part in parts)
            or stripped != unicodedata.normalize("NFC", stripped)
            or canonical in normalized
            or member.flag_bits & 0x1
            or file_type not in {0, stat.S_IFREG, stat.S_IFDIR}
            or (member.is_dir() and file_type == stat.S_IFREG)
            or (not member.is_dir() and file_type == stat.S_IFDIR)
            or member.file_size < 0
            or member.file_size > _MAX_FILE_BYTES
        ):
            raise ReleaseValidationError("locked wheel member is invalid")
        normalized.add(canonical)
        if member.is_dir():
            continue
        total_size += member.file_size
        if total_size > 256 * 1024 * 1024 or name in file_members:
            raise ReleaseValidationError("locked wheel inventory exceeds its bound")
        file_members[name] = member
    return file_members


def _installed_wheel_payloads(
    archive: zipfile.ZipFile,
    *,
    file_members: Mapping[str, zipfile.ZipInfo],
    records: Mapping[str, tuple[str, str]],
    record_name: str,
    wheel_dist_info: str,
) -> tuple[dict[str, bytes], dict[str, bytes]]:
    payloads: dict[str, bytes] = {}
    scripts: dict[str, bytes] = {}
    data_prefix = f"{wheel_dist_info.removesuffix('.dist-info')}.data/"
    for name, member in file_members.items():
        contents = archive.read(member)
        digest, size = records[name]
        if name == record_name:
            if digest or size:
                raise ReleaseValidationError("locked wheel RECORD authenticates itself")
            continue
        _validate_wheel_record_digest(contents, digest=digest, size=size)
        if name.startswith(data_prefix):
            data_path = name.removeprefix(data_prefix)
            category, separator, installed_name = data_path.partition("/")
            if separator != "/":
                raise ReleaseValidationError("locked wheel data scheme is unsupported")
            if category == "scripts":
                raw_mode = member.external_attr >> 16
                first_line = contents.partition(b"\n")[0]
                if (
                    _inside_path(installed_name) != installed_name
                    or PurePosixPath(installed_name).name != installed_name
                    or _SCRIPT_NAME.fullmatch(installed_name) is None
                    or installed_name in scripts
                    or stat.S_IFMT(raw_mode) != stat.S_IFREG
                    or stat.S_IMODE(raw_mode) != 0o755
                    or first_line in {b"#!python", b"#!pythonw"}
                ):
                    raise ReleaseValidationError("locked wheel script path is invalid")
                scripts[installed_name] = contents
                continue
            if category not in {"purelib", "platlib"}:
                raise ReleaseValidationError("locked wheel data scheme is unsupported")
            relative = installed_name
        else:
            first, separator, _remainder = name.partition("/")
            if separator and first.endswith(".data"):
                raise ReleaseValidationError("locked wheel data scheme is unsupported")
            relative = name
        if not relative or relative in payloads or _inside_path(relative) != relative:
            raise ReleaseValidationError("locked wheel install path is invalid")
        payloads[relative] = contents
    return payloads, scripts


def _validate_wheel_record_digest(contents: bytes, *, digest: str, size: str) -> None:
    encoded = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
    if digest != f"sha256={encoded.decode('ascii')}" or size != str(len(contents)):
        raise ReleaseValidationError("locked wheel RECORD does not authenticate its payload")


def _inside_path(value: str) -> str:
    if not value or "\\" in value or "\x00" in value or value.startswith("/"):
        raise ReleaseValidationError("installed path is invalid")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ReleaseValidationError("installed path is invalid")
    return PurePosixPath(*parts).as_posix()


def _validate_direct_url(contents: bytes, *, wheel: LockedWheel) -> None:
    if wheel.source_url is None:
        raise ReleaseValidationError("installed distribution has an unexpected direct URL")

    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def reject_constant(_value: str) -> object:
        raise ValueError("constant")

    try:
        decoded = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise ReleaseValidationError("installed direct URL is invalid") from exc
    if type(decoded) is not dict or set(decoded) != {"archive_info", "url"}:
        raise ReleaseValidationError("installed direct URL is invalid")
    archive = decoded.get("archive_info")
    if type(archive) is not dict or not set(archive).issubset({"hash", "hashes"}):
        raise ReleaseValidationError("installed direct URL is invalid")
    expected_hash = f"sha256={wheel.sha256}"
    if (
        decoded.get("url") != wheel.source_url
        or archive.get("hashes") != {"sha256": wheel.sha256}
        or ("hash" in archive and archive.get("hash") != expected_hash)
    ):
        raise ReleaseValidationError("installed direct URL does not match the locked wheel")


def _read_regular_file(path: Path, *, maximum: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(path, flags)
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
        current = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError("installed payload could not be read") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    identity = _entry_identity(before)
    if identity != _entry_identity(after) or identity != _entry_identity(current):
        raise ReleaseValidationError("installed payload changed while being read")
    return b"".join(chunks)


__all__ = [
    "QUALIFIED_PIP_VERSION",
    "QUALIFIED_PIP_WHEEL_FILENAME",
    "QUALIFIED_PIP_WHEEL_SHA256",
    "LockedWheel",
    "LockedWheelhouseSnapshot",
    "canonical_distribution_name",
    "canonical_locked_wheels",
    "distribution_identity_bytes",
    "inspect_locked_wheelhouse",
    "locked_wheel_scripts",
    "record_rows_bytes",
    "validate_locked_wheel_payloads",
    "validate_locked_wheelhouse_current",
]
