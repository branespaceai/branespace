"""Private non-secret bootstrap metadata for one installed Branespace home."""

from __future__ import annotations

import errno
import json
import os
import secrets
import stat
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Self
from uuid import RFC_4122, UUID, uuid4

from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

INSTALLED_RUNTIME_SCHEMA = "branespace.installed_runtime.v1"
INSTALLED_RUNTIME_FILENAME = "installed-runtime.json"
INSTALLED_RUNTIME_FILE_MODE = 0o600
INSTALLED_RUNTIME_MAX_BYTES = 1024
INSTALLED_RUNTIME_SHELL_HOST = "127.0.0.1"

_FIELDS = frozenset(
    {
        "schema",
        "installation_id",
        "shell_host",
        "shell_port",
        "initial_pairing_issued",
    }
)


class InstalledRuntimeMetadataError(RuntimeError):
    """Raised when installed-runtime identity or filesystem custody is invalid."""


@dataclass(frozen=True, slots=True)
class InstalledRuntimeMetadata:
    installation_id: str
    shell_port: int
    initial_pairing_issued: bool = False
    schema: str = INSTALLED_RUNTIME_SCHEMA
    shell_host: str = INSTALLED_RUNTIME_SHELL_HOST

    def __post_init__(self) -> None:
        if self.schema != INSTALLED_RUNTIME_SCHEMA:
            raise InstalledRuntimeMetadataError("installed-runtime schema is unsupported.")
        _canonical_uuid4(self.installation_id)
        if self.shell_host != INSTALLED_RUNTIME_SHELL_HOST:
            raise InstalledRuntimeMetadataError("installed-runtime Shell host is invalid.")
        if type(self.shell_port) is not int or not 1 <= self.shell_port <= 65535:
            raise InstalledRuntimeMetadataError("installed-runtime Shell port is invalid.")
        if type(self.initial_pairing_issued) is not bool:
            raise InstalledRuntimeMetadataError("installed-runtime pairing marker is invalid.")

    @classmethod
    def create(cls, *, shell_port: int) -> Self:
        return cls(installation_id=str(uuid4()), shell_port=shell_port)

    @classmethod
    def from_payload(cls, payload: object) -> Self:
        if type(payload) is not dict or set(payload) != _FIELDS:
            raise InstalledRuntimeMetadataError("installed-runtime metadata fields are invalid.")
        if any(type(key) is not str for key in payload):
            raise InstalledRuntimeMetadataError("installed-runtime metadata fields are invalid.")
        try:
            return cls(
                schema=payload["schema"],
                installation_id=payload["installation_id"],
                shell_host=payload["shell_host"],
                shell_port=payload["shell_port"],
                initial_pairing_issued=payload["initial_pairing_issued"],
            )
        except (KeyError, TypeError) as exc:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata fields are invalid."
            ) from exc

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "installation_id": self.installation_id,
            "shell_host": self.shell_host,
            "shell_port": self.shell_port,
            "initial_pairing_issued": self.initial_pairing_issued,
        }

    def mark_initial_pairing_issued(self) -> Self:
        return replace(self, initial_pairing_issued=True)

    def require_initial_pairing(self) -> Self:
        return replace(self, initial_pairing_issued=False)

    def rebind_shell_port(self, shell_port: int) -> Self:
        return replace(
            self,
            shell_port=shell_port,
            initial_pairing_issued=False,
        )

    @property
    def shell_origin(self) -> str:
        return f"http://{self.shell_host}:{self.shell_port}"


def load_installed_runtime_metadata(home: Path) -> InstalledRuntimeMetadata | None:
    app_home = resolve_home(home)
    config = app_home / "config"
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import private_directory

        try:
            with private_directory(config) as directory:
                raw = directory.read(INSTALLED_RUNTIME_FILENAME, INSTALLED_RUNTIME_MAX_BYTES)
                return None if raw is None else _metadata_from_bytes(raw)
        except (OSError, CoreStorageUnavailable) as exc:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata custody is unavailable."
            ) from exc
    if os.name != "posix":
        raise InstalledRuntimeMetadataError("installed-runtime metadata custody is unsupported.")

    directory_descriptor = _open_private_config_directory(config)
    try:
        try:
            descriptor = os.open(
                INSTALLED_RUNTIME_FILENAME,
                os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
                dir_fd=directory_descriptor,
            )
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata is unavailable."
            ) from exc
        try:
            _require_private_regular_file(descriptor)
            raw = _read_bounded(descriptor)
            _require_same_file(directory_descriptor, descriptor)
        finally:
            os.close(descriptor)
    finally:
        os.close(directory_descriptor)
    return _metadata_from_bytes(raw)


def persist_installed_runtime_metadata(
    home: Path,
    metadata: InstalledRuntimeMetadata,
) -> InstalledRuntimeMetadata:
    if type(metadata) is not InstalledRuntimeMetadata:
        raise InstalledRuntimeMetadataError("installed-runtime metadata is invalid.")
    exact = InstalledRuntimeMetadata.from_payload(metadata.to_payload())
    app_home = ensure_home(home)
    if os.name == "nt":
        return _publish_windows_metadata(app_home, exact, expected=None)
    existing = load_installed_runtime_metadata(app_home)
    if existing is not None:
        return _same_or_conflict(existing, exact)

    if os.name != "posix":
        raise InstalledRuntimeMetadataError(
            "atomic installed-runtime metadata publication is unsupported on this platform."
        )

    directory_descriptor = _open_private_config_directory(app_home / "config")
    temporary_name = f".{INSTALLED_RUNTIME_FILENAME}.{secrets.token_hex(16)}.tmp"
    descriptor: int | None = None
    temporary_exists = False
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW
        descriptor = os.open(
            temporary_name,
            flags,
            INSTALLED_RUNTIME_FILE_MODE,
            dir_fd=directory_descriptor,
        )
        temporary_exists = True
        os.fchmod(descriptor, INSTALLED_RUNTIME_FILE_MODE)
        _write_all(descriptor, _metadata_bytes(exact))
        os.fsync(descriptor)
        _require_private_regular_file(descriptor)
        os.close(descriptor)
        descriptor = None
        try:
            os.link(
                temporary_name,
                INSTALLED_RUNTIME_FILENAME,
                src_dir_fd=directory_descriptor,
                dst_dir_fd=directory_descriptor,
                follow_symlinks=False,
            )
        except FileExistsError:
            os.unlink(temporary_name, dir_fd=directory_descriptor)
            temporary_exists = False
            concurrent = load_installed_runtime_metadata(app_home)
            if concurrent is None:  # pragma: no cover - hostile concurrent unlink
                raise InstalledRuntimeMetadataError(
                    "installed-runtime metadata publication is uncertain."
                ) from None
            return _same_or_conflict(concurrent, exact)
        os.unlink(temporary_name, dir_fd=directory_descriptor)
        temporary_exists = False
        os.fsync(directory_descriptor)
    except InstalledRuntimeMetadataError:
        raise
    except OSError as exc:
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata could not be persisted."
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_exists:
            with suppress(OSError):
                os.unlink(temporary_name, dir_fd=directory_descriptor)
        os.close(directory_descriptor)

    loaded = load_installed_runtime_metadata(app_home)
    if loaded is None or loaded != exact:
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata publication could not be confirmed."
        )
    return loaded


def replace_installed_runtime_metadata(
    home: Path,
    *,
    expected: InstalledRuntimeMetadata,
    replacement: InstalledRuntimeMetadata,
) -> InstalledRuntimeMetadata:
    """Atomically replace one exact installed-runtime record under caller custody."""

    if (
        type(expected) is not InstalledRuntimeMetadata
        or type(replacement) is not InstalledRuntimeMetadata
    ):
        raise InstalledRuntimeMetadataError("installed-runtime metadata is invalid.")
    exact_expected = InstalledRuntimeMetadata.from_payload(expected.to_payload())
    exact_replacement = InstalledRuntimeMetadata.from_payload(replacement.to_payload())
    app_home = resolve_home(home)
    if os.name == "nt":
        return _publish_windows_metadata(app_home, exact_replacement, expected=exact_expected)
    if os.name != "posix":
        raise InstalledRuntimeMetadataError(
            "atomic installed-runtime metadata replacement is unsupported on this platform."
        )

    directory_descriptor = _open_private_config_directory(app_home / "config")
    current_descriptor: int | None = None
    temporary_descriptor: int | None = None
    temporary_name = f".{INSTALLED_RUNTIME_FILENAME}.{secrets.token_hex(16)}.tmp"
    temporary_exists = False
    try:
        try:
            current_descriptor = os.open(
                INSTALLED_RUNTIME_FILENAME,
                os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
                dir_fd=directory_descriptor,
            )
        except OSError as exc:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata is unavailable."
            ) from exc
        _require_private_regular_file(current_descriptor)
        current_raw = _read_bounded(current_descriptor)
        _require_same_file(directory_descriptor, current_descriptor)
        if _metadata_from_bytes(current_raw) != exact_expected:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata changed before replacement."
            )

        temporary_descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
            INSTALLED_RUNTIME_FILE_MODE,
            dir_fd=directory_descriptor,
        )
        temporary_exists = True
        os.fchmod(temporary_descriptor, INSTALLED_RUNTIME_FILE_MODE)
        _write_all(temporary_descriptor, _metadata_bytes(exact_replacement))
        os.fsync(temporary_descriptor)
        _require_private_regular_file(temporary_descriptor)
        os.close(temporary_descriptor)
        temporary_descriptor = None

        os.lseek(current_descriptor, 0, os.SEEK_SET)
        if _read_bounded(current_descriptor) != current_raw:
            raise InstalledRuntimeMetadataError(
                "installed-runtime metadata changed before replacement."
            )
        _require_same_file(directory_descriptor, current_descriptor)
        os.replace(
            temporary_name,
            INSTALLED_RUNTIME_FILENAME,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
        )
        temporary_exists = False
        os.fsync(directory_descriptor)
    except InstalledRuntimeMetadataError:
        raise
    except OSError as exc:
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata could not be replaced."
        ) from exc
    finally:
        if current_descriptor is not None:
            os.close(current_descriptor)
        if temporary_descriptor is not None:
            os.close(temporary_descriptor)
        if temporary_exists:
            with suppress(OSError):
                os.unlink(temporary_name, dir_fd=directory_descriptor)
        os.close(directory_descriptor)

    loaded = load_installed_runtime_metadata(app_home)
    if loaded != exact_replacement:
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata replacement could not be confirmed."
        )
    return loaded


def _publish_windows_metadata(
    home: Path,
    replacement: InstalledRuntimeMetadata,
    *,
    expected: InstalledRuntimeMetadata | None,
) -> InstalledRuntimeMetadata:
    """Serialize exact publication through existing private native bootstrap custody."""
    from branespace.bootstrap.windows.custody import locked_directory

    try:
        with locked_directory(
            home / "config",
            filename="installed-runtime-metadata.lock",
            exclusive=True,
            create=True,
            wait=True,
        ) as directory:
            raw = directory.read(INSTALLED_RUNTIME_FILENAME, INSTALLED_RUNTIME_MAX_BYTES)
            current = None if raw is None else _metadata_from_bytes(raw)
            if expected is None and current is not None:
                return _same_or_conflict(current, replacement)
            if expected is not None and current != expected:
                raise InstalledRuntimeMetadataError(
                    "installed-runtime metadata changed before replacement."
                )
            contents = _metadata_bytes(replacement)
            directory.publish(
                INSTALLED_RUNTIME_FILENAME,
                contents,
                INSTALLED_RUNTIME_MAX_BYTES,
                replace=expected is not None,
            )
            if directory.read(INSTALLED_RUNTIME_FILENAME, INSTALLED_RUNTIME_MAX_BYTES) != contents:
                raise InstalledRuntimeMetadataError(
                    "installed-runtime metadata publication could not be confirmed."
                )
            return replacement
    except (OSError, CoreStorageUnavailable) as exc:
        # A failed native rename acknowledgement may already have committed.
        # Leave the complete target/intent available; never retry or roll back.
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata publication could not be confirmed."
        ) from exc


def _metadata_from_bytes(raw: bytes) -> InstalledRuntimeMetadata:
    if not raw or len(raw) > INSTALLED_RUNTIME_MAX_BYTES:
        raise InstalledRuntimeMetadataError("installed-runtime metadata size is invalid.")
    try:
        text = raw.decode("utf-8", errors="strict")
        payload = json.loads(text, object_pairs_hook=_object_without_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise InstalledRuntimeMetadataError("installed-runtime metadata is malformed.") from exc
    metadata = InstalledRuntimeMetadata.from_payload(payload)
    if raw != _metadata_bytes(metadata):
        raise InstalledRuntimeMetadataError("installed-runtime metadata is not canonical.")
    return metadata


def _metadata_bytes(metadata: InstalledRuntimeMetadata) -> bytes:
    return (
        json.dumps(
            metadata.to_payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        + "\n"
    ).encode("ascii")


def _object_without_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate object key")
        result[key] = value
    return result


def _open_private_config_directory(path: Path) -> int:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
        status = os.fstat(descriptor)
    except OSError as exc:
        raise InstalledRuntimeMetadataError(
            "installed-runtime configuration custody is unavailable."
        ) from exc
    if not stat.S_ISDIR(status.st_mode) or stat.S_IMODE(status.st_mode) != 0o700:
        os.close(descriptor)
        raise InstalledRuntimeMetadataError(
            "installed-runtime configuration custody is not private."
        )
    return descriptor


def _require_private_regular_file(descriptor: int) -> None:
    status = os.fstat(descriptor)
    if not stat.S_ISREG(status.st_mode):
        raise InstalledRuntimeMetadataError("installed-runtime metadata must be a regular file.")
    if stat.S_IMODE(status.st_mode) != INSTALLED_RUNTIME_FILE_MODE:
        raise InstalledRuntimeMetadataError("installed-runtime metadata mode is not private.")
    if hasattr(os, "getuid") and status.st_uid != os.getuid():
        raise InstalledRuntimeMetadataError("installed-runtime metadata owner is invalid.")
    if status.st_nlink != 1:
        raise InstalledRuntimeMetadataError("installed-runtime metadata link count is invalid.")


def _require_same_file(directory_descriptor: int, descriptor: int) -> None:
    try:
        named = os.stat(
            INSTALLED_RUNTIME_FILENAME,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
    except OSError as exc:
        raise InstalledRuntimeMetadataError(
            "installed-runtime metadata changed while reading."
        ) from exc
    opened = os.fstat(descriptor)
    if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
        raise InstalledRuntimeMetadataError("installed-runtime metadata changed while reading.")


def _read_bounded(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(descriptor, min(4096, INSTALLED_RUNTIME_MAX_BYTES + 1 - total))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > INSTALLED_RUNTIME_MAX_BYTES:
            raise InstalledRuntimeMetadataError("installed-runtime metadata size is invalid.")


def _write_all(descriptor: int, value: bytes) -> None:
    view = memoryview(value)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:  # pragma: no cover - operating-system contract breach
            raise OSError(errno.EIO, "metadata write made no progress")
        view = view[written:]


def _canonical_uuid4(value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise InstalledRuntimeMetadataError("installation identity is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise InstalledRuntimeMetadataError("installation identity is invalid.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122 or parsed.version != 4:
        raise InstalledRuntimeMetadataError("installation identity is invalid.")
    return value


def _same_or_conflict(
    existing: InstalledRuntimeMetadata,
    proposed: InstalledRuntimeMetadata,
) -> InstalledRuntimeMetadata:
    if existing != proposed:
        raise InstalledRuntimeMetadataError("installed-runtime metadata conflicts with this home.")
    return existing


__all__ = (
    "INSTALLED_RUNTIME_FILENAME",
    "INSTALLED_RUNTIME_FILE_MODE",
    "INSTALLED_RUNTIME_SCHEMA",
    "InstalledRuntimeMetadata",
    "InstalledRuntimeMetadataError",
    "load_installed_runtime_metadata",
    "persist_installed_runtime_metadata",
    "replace_installed_runtime_metadata",
)
