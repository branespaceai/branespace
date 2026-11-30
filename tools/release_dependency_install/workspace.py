"""Private authenticated staging and canonical launcher publication."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import stat
import zipfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from tools.release_dependency_install.environment import (
    FreshEnvironment,
    core_launcher_bytes,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_environment import LockedWheel, locked_wheel_scripts
from tools.release_foundation.python_wheel import record_rows_bytes


@dataclass(frozen=True, slots=True)
class StagedWheelhouse:
    """Exact private copies used by the frozen pip bootstrap and resolver."""

    root: Path
    pip_wheel: Path


@contextmanager
def staged_wheelhouse(
    home: Path,
    *,
    wheels: Mapping[str, LockedWheel],
) -> Iterator[StagedWheelhouse]:
    """Stage captured wheel bytes and retain descriptors through pip execution."""

    if not wheels or "pip" not in wheels:
        raise ReleaseValidationError("staged wheel selection is invalid")
    root = home / "wheelhouse"
    try:
        root.mkdir(mode=0o700)
        directory = os.open(
            root,
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError as exc:
        raise ReleaseValidationError("private wheel staging is unavailable") from exc
    descriptors: dict[str, int] = {}
    identities: dict[str, tuple[int, ...]] = {}
    by_filename: dict[str, LockedWheel] = {}
    try:
        for wheel in wheels.values():
            if (
                wheel.filename in by_filename
                or wheel.filename != Path(wheel.filename).name
                or "\\" in wheel.filename
                or not wheel.filename.endswith(".whl")
                or hashlib.sha256(wheel.contents).hexdigest() != wheel.sha256
            ):
                raise ReleaseValidationError("staged wheel selection is invalid")
            descriptor = os.open(
                wheel.filename,
                os.O_RDWR
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=directory,
            )
            descriptors[wheel.filename] = descriptor
            by_filename[wheel.filename] = wheel
            _write_all(descriptor, wheel.contents)
            os.fchmod(descriptor, 0o600)
            os.fsync(descriptor)
            identities[wheel.filename] = _identity(os.fstat(descriptor))
        os.fsync(directory)
        _validate_stage(directory, descriptors, identities, by_filename)
        yield StagedWheelhouse(
            root=root,
            pip_wheel=root / wheels["pip"].filename,
        )
        _validate_stage(directory, descriptors, identities, by_filename)
    finally:
        for descriptor in descriptors.values():
            os.close(descriptor)
        os.close(directory)


def publish_canonical_launchers(
    environment: FreshEnvironment,
    *,
    wheels: Mapping[str, LockedWheel],
) -> None:
    """Remove every pip wrapper, then publish only wheel-authenticated RC launchers."""

    expected: dict[str, bytes] = {}
    if "ruff" in wheels:
        scripts = dict(locked_wheel_scripts(wheels["ruff"]))
        if set(scripts) != {"ruff"}:
            raise ReleaseValidationError("locked Ruff script inventory is invalid")
        expected["ruff"] = scripts["ruff"]
    if "branespace" in wheels:
        expected["branespace"] = core_launcher_bytes(
            wheels["branespace"].contents,
            python=environment.python,
        )
    original = {
        entry.relative.removeprefix("bin/")
        for entry in environment.entries
        if entry.relative.startswith("bin/") and "/" not in entry.relative.removeprefix("bin/")
    }
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    descriptor = -1
    try:
        descriptor = os.open(environment.python.parent, flags)
        for name in _stable_names(descriptor):
            if name in original:
                continue
            status = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if (
                not stat.S_ISREG(status.st_mode)
                or status.st_uid != os.geteuid()
                or status.st_nlink != 1
            ):
                raise ReleaseValidationError("pip generated an unsafe launcher")
            before = _identity(status)
            if _identity(os.stat(name, dir_fd=descriptor, follow_symlinks=False)) != before:
                raise ReleaseValidationError("pip launcher inventory changed")
            os.unlink(name, dir_fd=descriptor)
        os.fsync(descriptor)
        if set(_stable_names(descriptor)) != original:
            raise ReleaseValidationError("pip launcher cleanup was incomplete")
        for name, contents in sorted(expected.items()):
            file_descriptor = os.open(
                name,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_NOFOLLOW", 0),
                0o755,
                dir_fd=descriptor,
            )
            try:
                _write_all(file_descriptor, contents)
                os.fchmod(file_descriptor, 0o755)
                os.fsync(file_descriptor)
            finally:
                os.close(file_descriptor)
        os.fsync(descriptor)
        if set(_stable_names(descriptor)) != original | set(expected):
            raise ReleaseValidationError("canonical launcher publication was incomplete")
        for name, contents in expected.items():
            file_descriptor = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=descriptor,
            )
            try:
                status = os.fstat(file_descriptor)
                found = _read_all(file_descriptor, maximum=len(contents))
            finally:
                os.close(file_descriptor)
            if (
                found != contents
                or stat.S_IMODE(status.st_mode) != 0o755
                or status.st_uid != os.geteuid()
                or status.st_nlink != 1
            ):
                raise ReleaseValidationError("canonical launcher bytes are invalid")
    except OSError as exc:
        raise ReleaseValidationError("canonical launcher custody failed") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def canonicalize_core_receipt(
    environment: FreshEnvironment,
    *,
    core: LockedWheel,
    staged_archive: Path,
) -> None:
    """Replace the staged Core receipt with one reconstructed for the held artifact."""

    if core.source_url is None or hashlib.sha256(core.contents).hexdigest() != core.sha256:
        raise ReleaseValidationError("locked Core receipt authority is invalid")
    dist_info, rows = _locked_core_record(core)
    canonical_direct_url = _direct_url_bytes(core, source_url=core.source_url)
    staged_url = staged_archive.as_uri()
    directory = -1
    try:
        directory = _open_dist_info(environment.site_packages, dist_info)
        found_direct_url = _read_named_regular(directory, "direct_url.json", maximum=64 * 1024)
        found_record = _read_named_regular(directory, "RECORD", maximum=16 * 1024 * 1024)
        _validate_staged_direct_url(found_direct_url, core=core, staged_url=staged_url)
        if (
            _read_named_regular(directory, "INSTALLER", maximum=64) != b"pip\n"
            or _read_named_regular(directory, "REQUESTED", maximum=1) != b""
        ):
            raise ReleaseValidationError("installed Core generated metadata is invalid")
        expected_staged_record = _canonical_core_record(
            rows,
            dist_info=dist_info,
            direct_url=found_direct_url,
            launcher=core_launcher_bytes(
                core.contents, python=environment.python, disable_bytecode=False
            ),
        )
        try:
            found_rows = record_rows_bytes(found_record)
            expected_rows = record_rows_bytes(expected_staged_record)
        except ReleaseValidationError as exc:
            raise ReleaseValidationError("installed staged Core RECORD is invalid") from exc
        if sorted(found_rows) != sorted(expected_rows):
            raise ReleaseValidationError("installed staged Core RECORD is invalid")
        canonical_record = _canonical_core_record(
            rows,
            dist_info=dist_info,
            direct_url=canonical_direct_url,
            launcher=core_launcher_bytes(core.contents, python=environment.python),
        )
        _replace_named_regular(
            directory,
            "direct_url.json",
            canonical_direct_url,
            expected_old=found_direct_url,
        )
        _replace_named_regular(
            directory,
            "RECORD",
            canonical_record,
            expected_old=found_record,
        )
        os.fsync(directory)
        if (
            _read_named_regular(directory, "direct_url.json", maximum=64 * 1024)
            != canonical_direct_url
            or _read_named_regular(directory, "RECORD", maximum=16 * 1024 * 1024)
            != canonical_record
        ):
            raise ReleaseValidationError("canonical Core receipt publication is incomplete")
    except OSError as exc:
        raise ReleaseValidationError("canonical Core receipt custody failed") from exc
    finally:
        if directory >= 0:
            os.close(directory)


def _locked_core_record(
    core: LockedWheel,
) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    if dict(locked_wheel_scripts(core)):
        raise ReleaseValidationError("locked Core wheel has an unsupported native script")
    try:
        with zipfile.ZipFile(io.BytesIO(core.contents)) as archive:
            names = tuple(
                name
                for name in archive.namelist()
                if name.endswith(".dist-info/RECORD") and name.count("/") == 1
            )
            if len(names) != 1:
                raise ReleaseValidationError("locked Core RECORD inventory is invalid")
            record_name = names[0]
            rows = record_rows_bytes(archive.read(record_name))
    except (ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise ReleaseValidationError("locked Core RECORD inventory is invalid") from exc
    return record_name.removesuffix("/RECORD"), rows


def _canonical_core_record(
    rows: tuple[tuple[str, str, str], ...],
    *,
    dist_info: str,
    direct_url: bytes,
    launcher: bytes,
) -> bytes:
    record_path = f"{dist_info}/RECORD"
    data_prefix = f"{dist_info.removesuffix('.dist-info')}.data/"
    result: dict[str, tuple[str, str]] = {}
    for path, digest, size in rows:
        installed = path
        if path.startswith(data_prefix):
            category, separator, relative = path.removeprefix(data_prefix).partition("/")
            if separator != "/" or category not in {"purelib", "platlib"}:
                raise ReleaseValidationError("locked Core data scheme is unsupported")
            installed = relative
        if installed in result:
            raise ReleaseValidationError("locked Core RECORD inventory is ambiguous")
        result[installed] = (digest, size)
    if result.get(record_path) != ("", ""):
        raise ReleaseValidationError("locked Core RECORD authority is invalid")
    generated = {
        f"{dist_info}/INSTALLER": b"pip\n",
        f"{dist_info}/REQUESTED": b"",
        f"{dist_info}/direct_url.json": direct_url,
        "../../../bin/branespace": launcher,
    }
    if set(generated) & set(result):
        raise ReleaseValidationError("locked Core generated metadata is ambiguous")
    for path, contents in generated.items():
        result[path] = _record_digest(contents)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    for path, (digest, size) in sorted(result.items()):
        writer.writerow((path, digest, size))
    return stream.getvalue().encode()


def _direct_url_bytes(core: LockedWheel, *, source_url: str) -> bytes:
    return json.dumps(
        {
            "archive_info": {
                "hash": f"sha256={core.sha256}",
                "hashes": {"sha256": core.sha256},
            },
            "url": source_url,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")


def _validate_staged_direct_url(
    contents: bytes,
    *,
    core: LockedWheel,
    staged_url: str,
) -> None:
    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (RecursionError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise ReleaseValidationError("installed staged Core receipt is invalid") from exc
    archive = value.get("archive_info") if type(value) is dict else None
    if (
        type(value) is not dict
        or set(value) != {"archive_info", "url"}
        or type(archive) is not dict
        or not set(archive).issubset({"hash", "hashes"})
        or value.get("url") != staged_url
        or archive.get("hashes") != {"sha256": core.sha256}
        or ("hash" in archive and archive.get("hash") != f"sha256={core.sha256}")
    ):
        raise ReleaseValidationError("installed staged Core receipt is invalid")


def _record_digest(contents: bytes) -> tuple[str, str]:
    digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
    return f"sha256={digest.decode('ascii')}", str(len(contents))


def _open_dist_info(site_packages: Path, dist_info: str) -> int:
    if "/" in dist_info or not dist_info.endswith(".dist-info"):
        raise ReleaseValidationError("locked Core dist-info path is invalid")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    site = os.open(site_packages, flags)
    try:
        descriptor = os.open(dist_info, flags, dir_fd=site)
    finally:
        os.close(site)
    status = os.fstat(descriptor)
    if status.st_uid != os.geteuid() or stat.S_IMODE(status.st_mode) & 0o7022:
        os.close(descriptor)
        raise ReleaseValidationError("installed Core dist-info authority is unsafe")
    return descriptor


def _read_named_regular(directory: int, name: str, *, maximum: int) -> bytes:
    descriptor = os.open(
        name,
        os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        dir_fd=directory,
    )
    try:
        status = os.fstat(descriptor)
        contents = _read_all(descriptor, maximum=maximum)
        terminal = os.fstat(descriptor)
        named = os.stat(name, dir_fd=directory, follow_symlinks=False)
    finally:
        os.close(descriptor)
    if (
        not stat.S_ISREG(status.st_mode)
        or status.st_uid != os.geteuid()
        or status.st_nlink != 1
        or stat.S_IMODE(status.st_mode) & 0o7022
        or _identity(status) != _identity(terminal)
        or _identity(terminal) != _identity(named)
    ):
        raise ReleaseValidationError("installed Core metadata authority is unsafe")
    return contents


def _replace_named_regular(
    directory: int,
    name: str,
    contents: bytes,
    *,
    expected_old: bytes,
) -> None:
    pending = f".branespace-{name}.pending"
    old_descriptor = -1
    descriptor = -1
    published = False
    try:
        old_descriptor = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=directory,
        )
        old_status = os.fstat(old_descriptor)
        old_identity = _identity(old_status)
        named_old = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (
            not stat.S_ISREG(old_status.st_mode)
            or old_status.st_uid != os.geteuid()
            or old_status.st_nlink != 1
            or stat.S_IMODE(old_status.st_mode) & 0o7022
            or _identity(named_old) != old_identity
            or _read_all(old_descriptor, maximum=len(expected_old)) != expected_old
            or _identity(os.fstat(old_descriptor)) != old_identity
        ):
            raise ReleaseValidationError("installed Core metadata changed before publication")
        descriptor = os.open(
            pending,
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory,
        )
        _write_all(descriptor, contents)
        os.fchmod(descriptor, 0o600)
        os.fsync(descriptor)
        identity = _identity(os.fstat(descriptor))
        named = os.stat(pending, dir_fd=directory, follow_symlinks=False)
        current_old = os.fstat(old_descriptor)
        named_old = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (
            identity != _identity(named)
            or _identity(current_old) != old_identity
            or _identity(named_old) != old_identity
            or _read_all(old_descriptor, maximum=len(expected_old)) != expected_old
        ):
            raise ReleaseValidationError("canonical Core metadata stage changed")
        os.rename(pending, name, src_dir_fd=directory, dst_dir_fd=directory)
        published = True
        os.fsync(directory)
        target = os.stat(name, dir_fd=directory, follow_symlinks=False)
        terminal = os.fstat(descriptor)
        old_terminal = os.fstat(old_descriptor)
        if (
            _identity(target) != _identity(terminal)
            or old_terminal.st_nlink != 0
            or _read_all(descriptor, maximum=len(contents)) != contents
        ):
            raise ReleaseValidationError("canonical Core metadata publication changed")
    finally:
        if old_descriptor >= 0:
            os.close(old_descriptor)
        if descriptor >= 0:
            os.close(descriptor)
        if not published:
            with suppress(FileNotFoundError):
                os.unlink(pending, dir_fd=directory)


def _validate_stage(
    directory: int,
    descriptors: Mapping[str, int],
    identities: Mapping[str, tuple[int, ...]],
    wheels: Mapping[str, LockedWheel],
) -> None:
    if set(_stable_names(directory)) != set(wheels):
        raise ReleaseValidationError("private staged wheelhouse inventory changed")
    for filename, descriptor in descriptors.items():
        status = os.fstat(descriptor)
        named = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        contents = _read_all(descriptor, maximum=len(wheels[filename].contents))
        if (
            _identity(status) != identities[filename]
            or _identity(named) != identities[filename]
            or contents != wheels[filename].contents
        ):
            raise ReleaseValidationError("private staged wheel changed")


def _stable_names(descriptor: int) -> tuple[str, ...]:
    inventories: list[tuple[str, ...]] = []
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    for _attempt in range(2):
        listing = os.open(".", flags, dir_fd=descriptor)
        try:
            with os.scandir(listing) as iterator:
                inventories.append(tuple(sorted(entry.name for entry in iterator)))
        finally:
            os.close(listing)
    if inventories[0] != inventories[1]:
        raise ReleaseValidationError("private directory inventory is unstable")
    return inventories[0]


def _write_all(descriptor: int, contents: bytes) -> None:
    view = memoryview(contents)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise ReleaseValidationError("private release write made no progress")
        view = view[written:]


def _read_all(descriptor: int, *, maximum: int) -> bytes:
    os.lseek(descriptor, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    remaining = maximum + 1
    while remaining:
        chunk = os.read(descriptor, min(1024 * 1024, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    contents = b"".join(chunks)
    if len(contents) > maximum:
        raise ReleaseValidationError("private release file exceeds its bound")
    return contents


def _identity(status: os.stat_result) -> tuple[int, ...]:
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
        getattr(status, "st_flags", 0),
    )


__all__ = ("StagedWheelhouse", "publish_canonical_launchers", "staged_wheelhouse")
