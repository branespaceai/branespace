"""Exact installed Core and server-lock provenance for the live interpreter."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import sysconfig
import tomllib
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from tools.four_role_acceptance_support.acceptance_lock import FourRoleLock
from tools.four_role_acceptance_support.base import (
    AcceptanceConfig,
    FourRoleAcceptanceError,
    required_mapping,
    run_process,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_environment import (
    LockedWheel,
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
    require_isolated_release_interpreter,
    validate_locked_wheelhouse_current,
    validate_site_packages_inventory,
)
from tools.release_support.identity import CORE_VERSION, DEV_LOCK, REPOSITORY_ROOT, SERVER_LOCK

_EntryIdentity = tuple[int, int, int, int, int, int, int, int]
_MAX_AUTHORITY_FILE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class RuntimeEnvironmentSnapshot:
    """Exact wheel and installed-site bytes admitted before candidate execution."""

    wheelhouse: LockedWheelhouseSnapshot = field(repr=False)
    core_wheel: LockedWheel = field(repr=False)
    core_wheel_identity: _EntryIdentity
    site_packages: Path
    expected_packages: tuple[tuple[str, str], ...]
    locked_wheels: tuple[tuple[str, LockedWheel], ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _LockedDependencyCoordinate:
    version: str
    filename: str
    sha256: str
    source_url: str


def validate_installed_runtime(
    config: AcceptanceConfig,
    *,
    lock: FourRoleLock,
    expected_snapshot: RuntimeEnvironmentSnapshot | None = None,
) -> RuntimeEnvironmentSnapshot:
    """Authenticate the persistent installed runtime without importing Core first."""

    try:
        require_isolated_release_interpreter(context="four-role acceptance")
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Four-role interpreter startup is not isolated.") from exc
    server_lock = config.core.repository / SERVER_LOCK.relative_to(REPOSITORY_ROOT)
    server_lock_bytes = _read_regular_file(server_lock, label="server dependency lock")
    if (
        "sha256:" + hashlib.sha256(server_lock_bytes).hexdigest()
        != lock.server_dependency_lock_sha256
    ):
        raise FourRoleAcceptanceError("Server dependency lock does not match the release lock.")
    dev_lock = config.core.repository / DEV_LOCK.relative_to(REPOSITORY_ROOT)
    dev_lock_bytes = _read_regular_file(dev_lock, label="development dependency lock")
    if "sha256:" + hashlib.sha256(dev_lock_bytes).hexdigest() != lock.dev_dependency_lock_sha256:
        raise FourRoleAcceptanceError(
            "Development dependency lock does not match the release lock."
        )
    try:
        if expected_snapshot is None:
            wheelhouse = inspect_locked_wheelhouse(
                config.dependency_wheelhouse,
                dev_lock_bytes,
            )
        else:
            if (
                type(expected_snapshot) is not RuntimeEnvironmentSnapshot
                or expected_snapshot.wheelhouse.root != config.dependency_wheelhouse
            ):
                raise ReleaseValidationError("runtime environment snapshot is invalid")
            validate_locked_wheelhouse_current(expected_snapshot.wheelhouse)
            wheelhouse = expected_snapshot.wheelhouse
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Dependency wheelhouse closure is invalid.") from exc

    server_coordinates = _server_lock_coordinates(server_lock_bytes)
    expected_packages = {
        name: coordinate.version for name, coordinate in server_coordinates.items()
    }
    expected = {
        **expected_packages,
        "branespace": CORE_VERSION,
        "pip": "26.1.1",
    }
    site_packages = _authoritative_site_packages(config)
    try:
        core_wheel, core_identity = _locked_core_wheel(site_packages, lock=lock)
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Installed Core wheel authority is invalid.") from exc
    if expected_snapshot is not None and (
        expected_snapshot.core_wheel != core_wheel
        or expected_snapshot.core_wheel_identity != core_identity
        or expected_snapshot.site_packages != site_packages
        or dict(expected_snapshot.expected_packages) != expected
    ):
        raise FourRoleAcceptanceError("Installed runtime changed during acceptance.")
    try:
        selected_wheels = {name: wheelhouse[name] for name in (*expected_packages, "pip")}
    except KeyError as exc:
        raise FourRoleAcceptanceError(
            "Server dependency lock is not a subset of the development wheelhouse."
        ) from exc
    for name, coordinate in server_coordinates.items():
        wheel = selected_wheels[name]
        if (
            wheel.version != coordinate.version
            or wheel.filename != coordinate.filename
            or wheel.sha256 != coordinate.sha256
            or wheel.source_url != coordinate.source_url
        ):
            raise FourRoleAcceptanceError(
                "Server dependency wheel differs from the development wheelhouse."
            )
    locked_wheels = {
        name: _installed_wheel_coordinate(wheelhouse, wheel)
        for name, wheel in selected_wheels.items()
    }
    locked_wheels["branespace"] = core_wheel
    if expected_snapshot is not None and dict(expected_snapshot.locked_wheels) != locked_wheels:
        raise FourRoleAcceptanceError("Installed runtime changed during acceptance.")

    snapshot = RuntimeEnvironmentSnapshot(
        wheelhouse=wheelhouse,
        core_wheel=core_wheel,
        core_wheel_identity=core_identity,
        site_packages=site_packages,
        expected_packages=tuple(sorted(expected.items())),
        locked_wheels=tuple(sorted(locked_wheels.items())),
    )
    _validate_site_packages(
        site_packages,
        expected=expected,
        locked_wheels=locked_wheels,
    )
    inspection = _inspect_interpreter(config, site_packages=site_packages)
    installed = _installed_packages(inspection)
    if installed != expected:
        raise FourRoleAcceptanceError("Live interpreter package closure does not match the lock.")
    _validate_installed_wheel(
        config=config,
        lock=lock,
        inspection=inspection,
        site_packages=site_packages,
        expected_wheel=core_wheel,
        expected_identity=core_identity,
    )
    require_runtime_environment_current(snapshot)
    return snapshot


def _installed_wheel_coordinate(
    wheelhouse: LockedWheelhouseSnapshot,
    wheel: LockedWheel,
) -> LockedWheel:
    """Reject dependency direct URLs while retaining exact authenticated bytes."""

    if wheel.filename not in dict(wheelhouse.file_identities):
        raise FourRoleAcceptanceError("Dependency wheelhouse snapshot is incomplete.")
    return LockedWheel(
        filename=wheel.filename,
        version=wheel.version,
        sha256=wheel.sha256,
        contents=wheel.contents,
        source_url=None,
    )


def require_runtime_environment_current(snapshot: RuntimeEnvironmentSnapshot) -> None:
    """Re-prove the exact wheelhouse, Core artifact, and installed site closure."""

    if type(snapshot) is not RuntimeEnvironmentSnapshot:
        raise FourRoleAcceptanceError("Installed runtime snapshot is invalid.")
    try:
        validate_locked_wheelhouse_current(snapshot.wheelhouse)
        current_core, current_identity = _locked_core_wheel_from_url(
            snapshot.core_wheel.source_url,
            expected_sha256=snapshot.core_wheel.sha256,
        )
        if current_core != snapshot.core_wheel or current_identity != snapshot.core_wheel_identity:
            raise ReleaseValidationError("installed Core archive is no longer current")
        validate_site_packages_inventory(
            snapshot.site_packages,
            expected_packages=dict(snapshot.expected_packages),
            locked_wheels=dict(snapshot.locked_wheels),
        )
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Installed runtime is no longer current.") from exc


def _server_lock_packages(value: bytes) -> dict[str, str]:
    return {
        name: coordinate.version for name, coordinate in _server_lock_coordinates(value).items()
    }


def _server_lock_coordinates(value: bytes) -> dict[str, _LockedDependencyCoordinate]:
    try:
        decoded = tomllib.loads(value.decode("utf-8"))
    except (UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise FourRoleAcceptanceError("Server dependency lock is invalid.") from exc
    packages = decoded.get("packages")
    if decoded.get("lock-version") != "1.0" or type(packages) is not list or not packages:
        raise FourRoleAcceptanceError("Server dependency lock is invalid.")
    result: dict[str, _LockedDependencyCoordinate] = {}
    for item in packages:
        record = required_mapping(item, "server lock package")
        if set(record) != {"name", "version", "wheels"}:
            raise FourRoleAcceptanceError("Server dependency lock package is invalid.")
        name = _canonical_distribution_name(record.get("name"))
        version = record.get("version")
        wheels = record.get("wheels")
        if (
            type(version) is not str
            or not version
            or version != version.strip()
            or type(wheels) is not list
            or len(wheels) != 1
            or name in result
        ):
            raise FourRoleAcceptanceError("Server dependency lock package is invalid.")
        wheel = required_mapping(wheels[0], "server dependency wheel")
        hashes = required_mapping(wheel.get("hashes"), "server dependency wheel hashes")
        filename = wheel.get("name")
        source_url = wheel.get("url")
        sha256 = hashes.get("sha256")
        if (
            set(wheel) != {"name", "url", "hashes"}
            or set(hashes) != {"sha256"}
            or type(filename) is not str
            or filename != Path(filename).name
            or "\\" in filename
            or not filename.endswith(".whl")
            or type(source_url) is not str
            or not source_url
            or type(sha256) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", sha256)
        ):
            raise FourRoleAcceptanceError("Server dependency lock wheel is invalid.")
        result[name] = _LockedDependencyCoordinate(
            version=version,
            filename=filename,
            sha256=sha256,
            source_url=source_url,
        )
    return result


def _authoritative_site_packages(config: AcceptanceConfig) -> Path:
    executable = Path(sys.executable).absolute()
    if executable != config.python.absolute():
        raise FourRoleAcceptanceError("Artifact interpreter identity changed.")
    prefix = _canonical_path(sys.prefix, label="artifact environment")
    base_prefix = _canonical_path(sys.base_prefix, label="base interpreter")
    version = (sys.version_info.major, sys.version_info.minor)
    if (
        prefix == base_prefix
        or not executable.is_relative_to(prefix)
        or any(type(item) is not int or item < 0 for item in version)
    ):
        raise FourRoleAcceptanceError("Artifact interpreter is not an exact virtual environment.")
    purelib = _canonical_path(sysconfig.get_path("purelib"), label="artifact purelib")
    platlib = _canonical_path(sysconfig.get_path("platlib"), label="artifact platlib")
    expected = prefix / "lib" / f"python{version[0]}.{version[1]}" / "site-packages"
    if purelib != platlib or purelib != expected or not purelib.is_relative_to(prefix):
        raise FourRoleAcceptanceError("Artifact site-packages layout is ambiguous.")
    _validate_pyvenv_configuration(prefix)
    return purelib


def _validate_pyvenv_configuration(prefix: Path) -> None:
    path = prefix / "pyvenv.cfg"
    descriptor = -1
    try:
        named_before = path.lstat()
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) & 0o022
            or before.st_size <= 0
            or before.st_size > 16 * 1024
        ):
            raise FourRoleAcceptanceError("Artifact virtual-environment config is unsafe.")
        contents = os.read(descriptor, before.st_size + 1)
        after = os.fstat(descriptor)
        named_after = path.lstat()
    except OSError as exc:
        raise FourRoleAcceptanceError(
            "Artifact virtual-environment config is unavailable."
        ) from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if (
        len(contents) != before.st_size
        or _filesystem_identity(named_before) != _filesystem_identity(before)
        or _filesystem_identity(before) != _filesystem_identity(after)
        or _filesystem_identity(after) != _filesystem_identity(named_after)
    ):
        raise FourRoleAcceptanceError("Artifact virtual-environment config changed while read.")
    try:
        text = contents.decode("utf-8")
    except UnicodeError as exc:
        raise FourRoleAcceptanceError("Artifact virtual-environment config is invalid.") from exc
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if not separator or not key or not value or key in values:
            raise FourRoleAcceptanceError("Artifact virtual-environment config is invalid.")
        values[key] = value
    if values.get("include-system-site-packages", "").lower() != "false":
        raise FourRoleAcceptanceError("Artifact environment enables foreign site-packages.")


def _filesystem_identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _validate_site_packages(
    site_packages: Path,
    *,
    expected: dict[str, str],
    locked_wheels: dict[str, LockedWheel],
) -> None:
    try:
        validate_site_packages_inventory(
            site_packages,
            expected_packages=expected,
            locked_wheels=locked_wheels,
        )
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Artifact site-packages closure is invalid.") from exc


def _inspect_interpreter(
    config: AcceptanceConfig,
    *,
    site_packages: Path,
) -> dict[str, object]:
    script = """
import importlib.metadata
import json
import sys
from pathlib import Path

site_packages = Path(sys.argv[1]).resolve(strict=True)
sys.path.append(str(site_packages))
import branespace

packages = []
for distribution in importlib.metadata.distributions(path=[str(site_packages)]):
    packages.append([distribution.metadata.get("Name"), distribution.version])
core = importlib.metadata.distribution("branespace")
direct_url_text = core.read_text("direct_url.json")
print(json.dumps({
    "packages": packages,
    "core_direct_url": json.loads(direct_url_text) if direct_url_text else None,
    "core_module_file": str(Path(branespace.__file__).resolve()),
    "core_distribution_root": str(Path(core.locate_file("")).resolve()),
}, sort_keys=True, separators=(",", ":")))
"""
    result = run_process(
        [str(config.python), "-I", "-S", "-B", "-c", script, str(site_packages)],
        cwd=config.workspace,
        label="installed Core provenance inspection",
    )
    if result.stderr:
        raise FourRoleAcceptanceError("Installed Core provenance inspection wrote stderr.")
    try:
        decoded = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise FourRoleAcceptanceError("Installed Core provenance inspection is invalid.") from exc
    return required_mapping(decoded, "installed Core provenance")


def _installed_packages(inspection: dict[str, object]) -> dict[str, str]:
    values = inspection.get("packages")
    if type(values) is not list or not values:
        raise FourRoleAcceptanceError("Installed package inventory is invalid.")
    result: dict[str, str] = {}
    for item in values:
        if type(item) is not list or len(item) != 2 or type(item[1]) is not str or not item[1]:
            raise FourRoleAcceptanceError("Installed package inventory is invalid.")
        name = _canonical_distribution_name(item[0])
        if name in result:
            raise FourRoleAcceptanceError("Installed package inventory is ambiguous.")
        result[name] = item[1]
    return result


def _validate_installed_wheel(
    *,
    config: AcceptanceConfig,
    lock: FourRoleLock,
    inspection: dict[str, object],
    site_packages: Path,
    expected_wheel: LockedWheel,
    expected_identity: _EntryIdentity,
) -> None:
    direct_url = required_mapping(inspection.get("core_direct_url"), "Core direct URL")
    archive = required_mapping(direct_url.get("archive_info"), "Core archive provenance")
    hashes = required_mapping(archive.get("hashes"), "Core archive hashes")
    expected_raw_digest = lock.core_wheel_sha256.removeprefix("sha256:")
    if hashes != {"sha256": expected_raw_digest}:
        raise FourRoleAcceptanceError("Installed Core wheel hash does not match the lock.")
    url = direct_url.get("url")
    try:
        wheel, identity = _locked_core_wheel_from_url(
            url,
            expected_sha256=expected_raw_digest,
        )
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Installed Core wheel authority is invalid.") from exc
    if wheel != expected_wheel or identity != expected_identity:
        raise FourRoleAcceptanceError("Installed Core wheel changed during validation.")

    module = _canonical_path(inspection.get("core_module_file"), label="Core module")
    distribution_root = _canonical_path(
        inspection.get("core_distribution_root"),
        label="Core distribution root",
    )
    if (
        distribution_root != site_packages
        or not module.is_relative_to(site_packages)
        or module.is_relative_to(config.core.repository)
    ):
        raise FourRoleAcceptanceError("Live Core import is not the installed wheel.")


def _locked_core_wheel(
    site_packages: Path,
    *,
    lock: FourRoleLock,
) -> tuple[LockedWheel, _EntryIdentity]:
    direct_url_path = site_packages / f"branespace-{CORE_VERSION}.dist-info" / "direct_url.json"
    direct_url_bytes = _read_regular_file(direct_url_path, label="Core direct URL")
    try:
        direct_url = required_mapping(json.loads(direct_url_bytes), "Core direct URL")
    except json.JSONDecodeError as exc:
        raise FourRoleAcceptanceError("Installed Core direct URL is invalid.") from exc
    archive = required_mapping(direct_url.get("archive_info"), "Core archive provenance")
    hashes = required_mapping(archive.get("hashes"), "Core archive hashes")
    expected_sha256 = lock.core_wheel_sha256.removeprefix("sha256:")
    if hashes != {"sha256": expected_sha256}:
        raise FourRoleAcceptanceError("Installed Core wheel hash does not match the lock.")
    return _locked_core_wheel_from_url(
        direct_url.get("url"),
        expected_sha256=expected_sha256,
    )


def _locked_core_wheel_from_url(
    value: object,
    *,
    expected_sha256: str,
) -> tuple[LockedWheel, _EntryIdentity]:
    if type(value) is not str or not re.fullmatch(r"[\x20-\x7e]+", value):
        raise ReleaseValidationError("installed Core wheel URL is invalid")
    split = urllib.parse.urlsplit(value)
    if (
        split.scheme != "file"
        or split.netloc not in {"", "localhost"}
        or split.query
        or split.fragment
        or re.search(r"%(?![0-9A-Fa-f]{2})", split.path)
    ):
        raise ReleaseValidationError("installed Core was not loaded from a local wheel")
    try:
        decoded_path = urllib.parse.unquote_to_bytes(split.path).decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("installed Core wheel URL is invalid") from exc
    path = Path(decoded_path)
    if not path.is_absolute() or path.suffix != ".whl" or path.name != path.parts[-1]:
        raise ReleaseValidationError("installed Core archive path is invalid")
    contents, identity = _read_regular_file_with_identity(
        path,
        label="installed Core wheel",
    )
    if hashlib.sha256(contents).hexdigest() != expected_sha256:
        raise ReleaseValidationError("installed Core wheel bytes do not match the lock")
    return (
        LockedWheel(
            filename=path.name,
            version=CORE_VERSION,
            sha256=expected_sha256,
            contents=contents,
            source_url=value,
        ),
        identity,
    )


def _canonical_distribution_name(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise FourRoleAcceptanceError("Distribution name is invalid.")
    normalized = re.sub(r"[-_.]+", "-", value).lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalized):
        raise FourRoleAcceptanceError("Distribution name is invalid.")
    return normalized


def _canonical_path(value: object, *, label: str) -> Path:
    if type(value) is not str or not value:
        raise FourRoleAcceptanceError(f"{label} path is invalid.")
    try:
        return Path(value).resolve(strict=True)
    except OSError as exc:
        raise FourRoleAcceptanceError(f"{label} path is unavailable.") from exc


def _absolute_path(value: object, *, label: str) -> Path:
    if type(value) is not str or not value:
        raise FourRoleAcceptanceError(f"{label} path is invalid.")
    path = Path(value)
    if not path.is_absolute():
        raise FourRoleAcceptanceError(f"{label} path is invalid.")
    return path.absolute()


def _read_regular_file(path: Path, *, label: str) -> bytes:
    contents, _identity = _read_regular_file_with_identity(path, label=label)
    return contents


def _read_regular_file_with_identity(
    path: Path,
    *,
    label: str,
) -> tuple[bytes, _EntryIdentity]:
    descriptor = -1
    try:
        if not path.is_absolute() or path.absolute() != path.resolve(strict=True):
            raise FourRoleAcceptanceError(f"{label} path is not canonical.")
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        mode = stat.S_IMODE(before.st_mode)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or mode & 0o7022
            or before.st_size <= 0
            or before.st_size > _MAX_AUTHORITY_FILE_BYTES
        ):
            raise FourRoleAcceptanceError(f"{label} has an unsafe filesystem identity.")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise FourRoleAcceptanceError(f"{label} changed while being read.")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise FourRoleAcceptanceError(f"{label} changed while being read.")
        after = os.fstat(descriptor)
        named = path.lstat()
    except OSError as exc:
        raise FourRoleAcceptanceError(f"{label} could not be read.") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    identity = _filesystem_identity(before)
    if identity != _filesystem_identity(after) or identity != _filesystem_identity(named):
        raise FourRoleAcceptanceError(f"{label} changed while being read.")
    return b"".join(chunks), identity


__all__ = (
    "RuntimeEnvironmentSnapshot",
    "require_runtime_environment_current",
    "validate_installed_runtime",
)
