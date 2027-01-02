"""Exact installed-Core wheel custody for the production Web Shell launcher."""

from __future__ import annotations

import base64
import csv
import hashlib
import importlib.metadata
import io
import json
import os
import re
import stat
import zipfile
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

MAX_RELEASE_INPUT_BYTES = 128 * 1024 * 1024

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_WHEEL_HASH = re.compile(r"sha256=([A-Za-z0-9_-]{43})\Z")


class WebShellReleaseError(RuntimeError):
    """The selected Core/Shell release inputs are unsafe or incompatible."""


@dataclass(frozen=True, slots=True, repr=False)
class CapturedReleaseFile:
    role: str
    path: Path
    device: int
    inode: int
    mode: int
    links: int
    size: int
    modified_ns: int
    changed_ns: int
    contents: bytes

    @property
    def sha256(self) -> str:
        return sha256(self.contents)

    def __repr__(self) -> str:
        return f"CapturedReleaseFile(role={self.role!r}, path={self.path!r}, contents=<redacted>)"


def capture_release_file(path: Path, *, role: str) -> CapturedReleaseFile:
    return _capture_regular_file(path, role=role, allow_empty=False)


def _capture_regular_file(
    path: Path,
    *,
    role: str,
    allow_empty: bool,
) -> CapturedReleaseFile:
    if not isinstance(path, Path) or not path.is_absolute() or path != Path(os.path.normpath(path)):
        raise WebShellReleaseError(f"{role} path must be absolute and canonical.")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellReleaseError(f"{role} is unavailable.") from exc
    if resolved != path:
        raise WebShellReleaseError(f"{role} path must be exact and fully resolved.")
    if os.name == "nt":
        return _capture_windows_file(path, role=role, allow_empty=allow_empty)
    try:
        named = path.lstat()
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise WebShellReleaseError(f"{role} is unavailable.") from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or _stable_state(named) != _stable_state(opened)
            or not 0 <= opened.st_size <= MAX_RELEASE_INPUT_BYTES
            or (opened.st_size == 0 and not allow_empty)
        ):
            raise WebShellReleaseError(f"{role} is not one bounded regular file.")
        chunks: list[bytes] = []
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                raise WebShellReleaseError(f"{role} ended early.")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1) or _stable_state(os.fstat(descriptor)) != _stable_state(opened):
            raise WebShellReleaseError(f"{role} changed during capture.")
        if _stable_state(path.lstat()) != _stable_state(opened):
            raise WebShellReleaseError(f"{role} binding changed during capture.")
        return CapturedReleaseFile(
            role=role,
            path=path,
            device=opened.st_dev,
            inode=opened.st_ino,
            mode=opened.st_mode,
            links=opened.st_nlink,
            size=opened.st_size,
            modified_ns=opened.st_mtime_ns,
            changed_ns=opened.st_ctime_ns,
            contents=b"".join(chunks),
        )
    finally:
        os.close(descriptor)


@contextmanager
def windows_release_directory(path: Path):
    """Pin local NTFS ancestors without assuming private application inputs."""
    from branespace.bootstrap.windows.custody import _path_parts
    from branespace.bootstrap.windows.files import WindowsBootstrapApi
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if not isinstance(path, Path) or not path.is_absolute() or path != Path(os.path.normpath(path)):
        raise WebShellReleaseError("Windows release directory must be absolute and canonical.")
    # Embedded Python preserves this local DOS prefix in distribution paths.
    # The native walker builds its own NT root; retain the original file path
    # for exact resolution and identity, and keep UNC/device roots refused.
    if re.match(r"^\\\\\?\\[A-Za-z]:\\", str(path)):
        path = Path(str(path)[4:])
    try:
        api = WindowsBootstrapApi()
        with ExitStack() as stack:
            current = None
            for index, name in enumerate(_path_parts(path)):
                current = stack.enter_context(api.opened(current, name, directory=True))
                if index == 0:
                    api.local_volume(current)
            api.no_named_streams(current, api.facts(current))
            yield api, current
    except (OSError, CoreStorageUnavailable) as exc:
        raise WebShellReleaseError("Windows release-file custody is unavailable.") from exc


def _capture_windows_file(path: Path, *, role: str, allow_empty: bool) -> CapturedReleaseFile:
    from branespace.bootstrap.windows.custody import _component
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    try:
        _component(path.name)
        with (
            windows_release_directory(path.parent) as (api, parent),
            api.opened(parent, path.name, directory=False) as handle,
        ):
            before = api.facts(handle)
            api.no_named_streams(handle, before)
            if before.size > MAX_RELEASE_INPUT_BYTES or (not before.size and not allow_empty):
                raise WebShellReleaseError(f"{role} is not one bounded regular file.")
            raw = api.read(handle, MAX_RELEASE_INPUT_BYTES)
            api.no_named_streams(handle, before)
            with api.opened(parent, path.name, directory=False) as named:
                if api.facts(named) != before or api.facts(handle) != before:
                    raise WebShellReleaseError(f"{role} changed during capture.")
            if len(raw) != before.size:
                raise WebShellReleaseError(f"{role} changed during capture.")
            # These are process-local comparison coordinates, never portable
            # release identity. Preserve all native attributes and 128-bit IDs.
            return CapturedReleaseFile(
                role=role,
                path=path,
                device=before.volume,
                inode=int.from_bytes(before.identifier, "little"),
                mode=before.attributes,
                links=before.links,
                size=before.size,
                modified_ns=before.write_time * 100,
                changed_ns=before.change_time * 100,
                contents=raw,
            )
    except (OSError, CoreStorageUnavailable) as exc:
        raise WebShellReleaseError(f"{role} is not one bounded regular file.") from exc


def revalidate_windows_materialization(
    root: Path,
    payloads: Mapping[str, bytes],
    *,
    expected: set[str],
    archive_root: str,
) -> None:
    """Verify every materialized Web Shell file while pinning NTFS directories once."""
    from branespace.bootstrap.windows.custody import _component
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if not root.is_absolute() or root != Path(os.path.normpath(root)):
        raise WebShellReleaseError("Web Shell materialization path must be absolute and canonical.")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise WebShellReleaseError("Web Shell materialization is unavailable.") from exc
    if resolved != root:
        raise WebShellReleaseError(
            "Web Shell materialization path must be exact and fully resolved."
        )
    try:
        with windows_release_directory(root) as (api, root_handle), ExitStack() as stack:
            directories: dict[tuple[str, ...], Any] = {(): root_handle}
            for relative in sorted(expected):
                parts = PurePosixPath(relative).parts
                rel_dirs, filename = parts[:-1], parts[-1]
                _component(filename)
                for depth in range(1, len(rel_dirs) + 1):
                    key = rel_dirs[:depth]
                    if key not in directories:
                        _component(rel_dirs[depth - 1])
                        child = stack.enter_context(
                            api.opened(
                                directories[rel_dirs[: depth - 1]],
                                rel_dirs[depth - 1],
                                directory=True,
                            )
                        )
                        api.no_named_streams(child, api.facts(child))
                        directories[key] = child
                parent = directories[rel_dirs]
                with api.opened(parent, filename, directory=False) as handle:
                    before = api.facts(handle)
                    api.no_named_streams(handle, before)
                    if before.size > MAX_RELEASE_INPUT_BYTES:
                        raise WebShellReleaseError(
                            "Web Shell materialization is not one bounded regular file."
                        )
                    raw = api.read(handle, MAX_RELEASE_INPUT_BYTES)
                    api.no_named_streams(handle, before)
                    with api.opened(parent, filename, directory=False) as named:
                        if api.facts(named) != before or api.facts(handle) != before:
                            raise WebShellReleaseError(
                                "Web Shell materialization changed during capture."
                            )
                if len(raw) != before.size:
                    raise WebShellReleaseError("Web Shell materialization changed during capture.")
                if raw != payloads[f"{archive_root}/{relative}"]:
                    raise WebShellReleaseError("Web Shell materialization payload differs.")
    except (OSError, CoreStorageUnavailable) as exc:
        raise WebShellReleaseError(
            "Web Shell materialization is not one bounded regular file."
        ) from exc


def _verify_windows_installed_package_rows(
    *,
    archive: zipfile.ZipFile,
    package_root: Path,
    package_rows: Mapping[str, tuple[str, int]],
) -> None:
    """Pin the NTFS package directory tree once rather than re-walking ancestors per file."""
    from branespace.bootstrap.windows.custody import _component
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if not package_root.is_absolute() or package_root != Path(os.path.normpath(package_root)):
        raise WebShellReleaseError("installed Core package path must be absolute and canonical.")
    try:
        resolved_root = package_root.resolve(strict=True)
    except OSError as exc:
        raise WebShellReleaseError("installed Core package is unavailable.") from exc
    if resolved_root != package_root:
        raise WebShellReleaseError("installed Core package path must be exact and fully resolved.")
    try:
        with windows_release_directory(package_root) as (api, root_handle), ExitStack() as stack:
            directories: dict[tuple[str, ...], Any] = {(): root_handle}
            for path, (expected_hash, expected_size) in package_rows.items():
                payload = archive.read(path)
                if len(payload) != expected_size or _wheel_payload_hash(payload) != expected_hash:
                    raise WebShellReleaseError("Core wheel RECORD does not match its payload.")
                parts = PurePosixPath(path).parts
                if not parts or parts[0] != "branespace" or len(parts) < 2:
                    raise WebShellReleaseError("installed Core file path is invalid.")
                rel_dirs = parts[1:-1]
                filename = parts[-1]
                _component(filename)
                for depth in range(1, len(rel_dirs) + 1):
                    key = rel_dirs[:depth]
                    if key not in directories:
                        segment = rel_dirs[depth - 1]
                        _component(segment)
                        child = stack.enter_context(
                            api.opened(directories[rel_dirs[: depth - 1]], segment, directory=True)
                        )
                        api.no_named_streams(child, api.facts(child))
                        directories[key] = child
                parent_handle = directories[rel_dirs]
                with api.opened(parent_handle, filename, directory=False) as handle:
                    before = api.facts(handle)
                    api.no_named_streams(handle, before)
                    if before.size > MAX_RELEASE_INPUT_BYTES:
                        raise WebShellReleaseError(
                            "installed Core file is not one bounded regular file."
                        )
                    raw = api.read(handle, MAX_RELEASE_INPUT_BYTES)
                    api.no_named_streams(handle, before)
                    with api.opened(parent_handle, filename, directory=False) as named:
                        if api.facts(named) != before or api.facts(handle) != before:
                            raise WebShellReleaseError(
                                "installed Core file changed during capture."
                            )
                    if len(raw) != before.size:
                        raise WebShellReleaseError("installed Core file changed during capture.")
                if len(raw) != expected_size or _wheel_payload_hash(raw) != expected_hash:
                    raise WebShellReleaseError("installed Core differs from its exact wheel.")
    except WebShellReleaseError:
        raise
    except (OSError, CoreStorageUnavailable) as exc:
        raise WebShellReleaseError("installed Core file is not one bounded regular file.") from exc


def require_distinct_roles(captured: Mapping[str, CapturedReleaseFile]) -> None:
    identities = {(value.device, value.inode) for value in captured.values()}
    if len(identities) != len(captured):
        raise WebShellReleaseError("Web Shell release input roles overlap.")


def strict_canonical_object(contents: bytes, *, label: str) -> dict[str, object]:
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise WebShellReleaseError(f"{label} is not strict JSON.") from exc
    if type(value) is not dict or contents != canonical_json_bytes(value):
        raise WebShellReleaseError(f"{label} is not canonical JSON.")
    return value


def canonical_json_bytes(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (RecursionError, TypeError, UnicodeError, ValueError) as exc:
        raise WebShellReleaseError("Web Shell release value is not encodable.") from exc


def mapping(value: object, *, label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise WebShellReleaseError(f"{label} is invalid.")
    return value


def require_digest(value: object, *, label: str) -> str:
    if type(value) is not str or _DIGEST.fullmatch(value) is None:
        raise WebShellReleaseError(f"{label} is invalid.")
    return value


def sha256(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


def require_installed_core_matches_wheel(
    wheel: bytes,
    *,
    expected_wheel_sha256: str,
    distribution_name: str,
) -> str:
    if sha256(wheel) != require_digest(expected_wheel_sha256, label="Core wheel digest"):
        raise WebShellReleaseError("Core wheel digest differs.")
    try:
        distribution = importlib.metadata.distribution(distribution_name)
    except importlib.metadata.PackageNotFoundError as exc:
        raise WebShellReleaseError("installed Core distribution is unavailable.") from exc
    _require_executing_launcher_from_distribution(distribution)
    direct_url = distribution.read_text("direct_url.json")
    if direct_url is not None:
        try:
            direct = json.loads(direct_url)
        except json.JSONDecodeError as exc:
            raise WebShellReleaseError("installed Core direct-url metadata is invalid.") from exc
        if (
            isinstance(direct, dict)
            and isinstance(direct.get("dir_info"), dict)
            and direct["dir_info"].get("editable") is True
        ):
            raise WebShellReleaseError("editable Core installations are not production-launchable.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(wheel))
    except zipfile.BadZipFile as exc:
        raise WebShellReleaseError("Core wheel is invalid.") from exc
    with archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or any(_unsafe_wheel_path(name) for name in names):
            raise WebShellReleaseError("Core wheel inventory is unsafe.")
        record_names = [name for name in names if name.endswith(".dist-info/RECORD")]
        if len(record_names) != 1:
            raise WebShellReleaseError("Core wheel RECORD is unavailable.")
        rows = _wheel_record_rows(archive.read(record_names[0]))
        package_rows = {
            path: coordinate for path, coordinate in rows.items() if path.startswith("branespace/")
        }
        if not package_rows:
            raise WebShellReleaseError("Core wheel contains no Branespace package.")
        installed_record = distribution.read_text("RECORD")
        if installed_record is None:
            raise WebShellReleaseError("installed Core RECORD is unavailable.")
        if _installed_package_record_rows(installed_record) != package_rows:
            raise WebShellReleaseError("installed Core RECORD differs from its exact wheel.")
        package_root = Path(distribution.locate_file("branespace")).absolute()
        if os.name == "nt":
            _verify_windows_installed_package_rows(
                archive=archive,
                package_root=package_root,
                package_rows=package_rows,
            )
        else:
            for path, (expected_hash, expected_size) in package_rows.items():
                payload = archive.read(path)
                if len(payload) != expected_size or _wheel_payload_hash(payload) != expected_hash:
                    raise WebShellReleaseError("Core wheel RECORD does not match its payload.")
                installed = Path(distribution.locate_file(path))
                captured = _capture_regular_file(
                    installed.absolute(),
                    role="installed Core file",
                    allow_empty=True,
                )
                if (
                    captured.size != expected_size
                    or _wheel_payload_hash(captured.contents) != expected_hash
                ):
                    raise WebShellReleaseError("installed Core differs from its exact wheel.")
        try:
            package_status = package_root.lstat()
        except OSError as exc:
            raise WebShellReleaseError("installed Core package is unavailable.") from exc
        if not stat.S_ISDIR(package_status.st_mode) or package_root.is_symlink():
            raise WebShellReleaseError("installed Core package root is unsafe.")
        observed: set[str] = set()
        for path in package_root.rglob("*"):
            named = path.lstat()
            if (
                "__pycache__" in path.parts
                or path.name.endswith(".pyc")
                or stat.S_ISLNK(named.st_mode)
                or not (stat.S_ISDIR(named.st_mode) or stat.S_ISREG(named.st_mode))
            ):
                raise WebShellReleaseError("installed Core package inventory is unsafe.")
            if stat.S_ISREG(named.st_mode):
                observed.add(path.relative_to(package_root).as_posix())
        expected = {path.removeprefix("branespace/") for path in package_rows}
        if observed != expected:
            raise WebShellReleaseError("installed Core package inventory differs from its wheel.")
    return distribution.version


def _require_executing_launcher_from_distribution(distribution: Any) -> None:
    expected = Path(
        distribution.locate_file("branespace/app/runtime/web_shell/installed_core.py")
    ).absolute()
    executing = Path(__file__).absolute()
    try:
        expected_status = expected.lstat()
        executing_status = executing.lstat()
    except OSError as exc:
        raise WebShellReleaseError("executing Core launcher origin is unavailable.") from exc
    if (
        executing != expected
        or _stable_state(executing_status) != _stable_state(expected_status)
        or not stat.S_ISREG(executing_status.st_mode)
        or executing_status.st_nlink != 1
    ):
        raise WebShellReleaseError(
            "executing Core launcher does not originate from its installed distribution."
        )


def _wheel_record_rows(contents: bytes) -> dict[str, tuple[str, int]]:
    try:
        rows = list(csv.reader(io.StringIO(contents.decode("utf-8", errors="strict"))))
    except (csv.Error, UnicodeDecodeError) as exc:
        raise WebShellReleaseError("Core wheel RECORD is invalid.") from exc
    result: dict[str, tuple[str, int]] = {}
    for row in rows:
        if len(row) != 3 or not row[0] or row[0] in result:
            raise WebShellReleaseError("Core wheel RECORD is invalid.")
        if row[1] == "" and row[2] == "" and row[0].endswith(".dist-info/RECORD"):
            continue
        match = _WHEEL_HASH.fullmatch(row[1])
        if match is None or not row[2].isdigit():
            raise WebShellReleaseError("Core wheel RECORD coordinate is invalid.")
        result[row[0]] = (match.group(1), int(row[2]))
    return result


def _installed_package_record_rows(contents: str) -> dict[str, tuple[str, int]]:
    try:
        rows = csv.reader(io.StringIO(contents, newline=""), strict=True)
        result: dict[str, tuple[str, int]] = {}
        for row in rows:
            if len(row) != 3 or not row[0]:
                raise WebShellReleaseError("installed Core RECORD is invalid.")
            if not row[0].startswith("branespace/"):
                continue
            if row[0] in result or _unsafe_wheel_path(row[0]):
                raise WebShellReleaseError("installed Core RECORD is invalid.")
            match = _WHEEL_HASH.fullmatch(row[1])
            if match is None or not row[2].isdigit():
                raise WebShellReleaseError("installed Core RECORD coordinate is invalid.")
            result[row[0]] = (match.group(1), int(row[2]))
    except (csv.Error, UnicodeError) as exc:
        raise WebShellReleaseError("installed Core RECORD is invalid.") from exc
    return result


def _wheel_payload_hash(contents: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=").decode("ascii")


def _unsafe_wheel_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        not value
        or "\\" in value
        or path.is_absolute()
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
    )


def _stable_state(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> Any:
    raise ValueError(f"unsupported JSON number: {value}")


DESKTOP_RELEASE_INPUTS_SCHEMA_ID = "branespace.desktop_release_inputs.v1"


def _closed_release_object(value: object, fields: set[str], label: str) -> dict:
    result = mapping(value, label=label)
    if set(result) != fields:
        raise WebShellReleaseError(f"{label} has missing or unknown fields.")
    return result


def validate_desktop_release_inputs(value: object) -> dict:
    """Close platform-neutral desktop identities, without asserting qualification."""
    from branespace.app.runtime.web_shell.runtime_support import (
        SupportProfileError,
        _os_version,
        version,
    )

    record = _closed_release_object(
        value,
        {"schema_id", "schema_version", "release", "source_pins", "artifacts", "observed_host"},
        "Desktop release inputs",
    )
    if (
        record["schema_id"] != DESKTOP_RELEASE_INPUTS_SCHEMA_ID
        or type(record["schema_version"]) is not int
        or record["schema_version"] != 1
    ):
        raise WebShellReleaseError("Desktop release input schema is unsupported.")
    release = _closed_release_object(record["release"], {"product", "version"}, "Desktop release")
    if (
        release["product"] != "branespace"
        or type(release["version"]) is not str
        or re.fullmatch(
            r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:(?:a|b|rc)[1-9][0-9]{0,3})?",
            release["version"],
        )
        is None
    ):
        raise WebShellReleaseError("Desktop release version is invalid.")
    pins = _closed_release_object(record["source_pins"], {"core"}, "Desktop source pins")
    core = _closed_release_object(pins["core"], {"repository_id", "commit"}, "Desktop Core source")
    if (
        core["repository_id"] != "branespace"
        or type(core["commit"]) is not str
        or re.fullmatch(r"[0-9a-f]{40}", core["commit"]) is None
    ):
        raise WebShellReleaseError("Desktop Core source coordinate is invalid.")
    artifacts = _closed_release_object(
        record["artifacts"],
        {"core_wheel", "runtime_preparation", "dependency_lock", "starter_inventory"},
        "Desktop artifact coordinates",
    )
    for role, artifact in artifacts.items():
        require_digest(_closed_release_object(artifact, {"sha256"}, role)["sha256"], label=role)
    host = _closed_release_object(
        record["observed_host"],
        {
            "operating_system",
            "operating_system_version",
            "architecture",
            "python_implementation",
            "python_version",
            "libc_family",
            "libc_version",
            "windows_kind",
            "systemd_version",
        },
        "Desktop observed host",
    )
    name = host["operating_system"]
    if (
        name not in ("macos", "linux", "windows")
        or host["architecture"] not in ("arm64", "x86_64")
        or host["python_implementation"] != "CPython"
        or type(host["python_version"]) is not str
        or re.fullmatch(r"3\.14\.(?:0|[1-9][0-9]{0,5})", host["python_version"]) is None
        or type(host["systemd_version"]) is not int
        or (name == "linux" and not 1 <= host["systemd_version"] <= 9999)
        or (name != "linux" and host["systemd_version"] != 0)
        or (
            name == "windows" and host["windows_kind"] not in ("client", "server", "server_desktop")
        )
        or (name != "windows" and host["windows_kind"] != "")
        or (name == "linux" and host["libc_family"] not in ("glibc", "musl"))
        or (name != "linux" and (host["libc_family"] != "" or host["libc_version"] != ""))
    ):
        raise WebShellReleaseError("Desktop native host observation is incomplete or invalid.")
    try:
        version(_os_version(name, host["operating_system_version"]))
        if name == "linux":
            version(host["libc_version"])
    except SupportProfileError as error:
        raise WebShellReleaseError("Desktop native host observation is invalid.") from error
    return record


def release_observed_host(lock: Mapping[str, object]) -> dict:
    """V1 keeps its historical field; new inputs describe observations only."""
    if lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
        return validate_desktop_release_inputs(lock)["observed_host"]
    return mapping(lock.get("qualified_host"), label="Core qualified host")


def validate_desktop_runtime_binding(
    record: Mapping[str, object], *, preparation_bytes: bytes, starter_bytes: bytes
) -> None:
    """Bind the exact prepared interpreter/dependencies and starter plugin inventory."""
    from branespace.app.runtime.web_shell.runtime_support import architecture

    validate_desktop_release_inputs(record)
    artifacts = record["artifacts"]
    if (
        sha256(preparation_bytes) != artifacts["runtime_preparation"]["sha256"]
        or sha256(starter_bytes) != artifacts["starter_inventory"]["sha256"]
    ):
        raise WebShellReleaseError("Prepared runtime or starter inventory differs from release.")
    try:
        prepared = json.loads(preparation_bytes, object_pairs_hook=_unique_object)
        starter = json.loads(starter_bytes, object_pairs_hook=_unique_object)
        if (
            prepared["schema"] != "branespace.desktop_runtime_preparation.v1"
            or architecture(prepared["architecture"]) != record["observed_host"]["architecture"]
            or prepared["dependency_lock_sha256"]
            != artifacts["dependency_lock"]["sha256"].removeprefix("sha256:")
            or prepared["starter_inventory_sha256"]
            != artifacts["starter_inventory"]["sha256"].removeprefix("sha256:")
            or prepared["packages"]["branespace"]["sha256"]
            != artifacts["core_wheel"]["sha256"].removeprefix("sha256:")
            or prepared["packages"]["branespace"]["version"] != record["release"]["version"]
            or starter["schema"] != "branespace.desktop_starter_inventory.v1"
            or type(starter["plugins"]) is not dict
            or not 1 <= len(starter["plugins"]) <= 512
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, UnicodeError) as error:
        raise WebShellReleaseError("Prepared runtime coordinates differ from release.") from error


def require_desktop_runtime_binding(record: Mapping[str, object], runtime: Path) -> None:
    prepared = capture_release_file(runtime / "desktop-runtime.json", role="Runtime preparation")
    starter = capture_release_file(
        runtime.parent / "starter-plugins.json", role="Starter inventory"
    )
    validate_desktop_runtime_binding(
        record, preparation_bytes=prepared.contents, starter_bytes=starter.contents
    )


def require_desktop_observed_support(record: Mapping[str, object], profile: object) -> None:
    from branespace.app.runtime.web_shell.runtime_support import RuntimeHost, require_supported_host

    host = validate_desktop_release_inputs(record)["observed_host"]
    require_supported_host(
        profile,
        RuntimeHost(
            **{key: item for key, item in host.items() if key != "operating_system_version"},
            os_version=host["operating_system_version"],
        ),
    )
