from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from branespace.app.services.backups.dtos import (
    NodeSnapshotError,
    NodeSnapshotInspection,
    SnapshotDatabaseEntry,
    SnapshotDirectoryEntry,
    SnapshotFileEntry,
)
from branespace.data_layer.sqlite.database.snapshot_inspection import (
    CORE_DATABASE_RELATIVE_PATH,
    PLUGIN_DATABASE_RELATIVE_PATH_PATTERN,
)

SNAPSHOT_FORMAT = "branespace.offline_node_snapshot.v1"
SNAPSHOT_MANIFEST_NAME = "manifest.json"
SNAPSHOT_PAYLOAD_NAME = "home"
SNAPSHOT_ROOT_MODE = 0o700
SNAPSHOT_MANIFEST_MODE = 0o400

INCLUDED_HOME_ROOTS = ("config", "data", "objects", "plugins", "runtime_artifacts")
REQUIRED_INCLUDED_HOME_ROOTS = ("config", "data", "objects", "plugins")
EXCLUDED_HOME_ROOTS = ("logs", "runs", "secrets")
RECREATED_EMPTY_HOME_ROOTS = EXCLUDED_HOME_ROOTS
EXTERNAL_REPROVISIONING = (
    "environment_and_dotenv_secret_values",
    "macos_keychain_secret_values",
    "plugin_source_catalogs",
)

MAX_MANIFEST_BYTES = 64 * 1024 * 1024
MAX_INVENTORY_ENTRIES = 1_000_000
_MAX_RELATIVE_PATH_BYTES = 4096
_MAX_RELATIVE_PATH_DEPTH = 128
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_UTC_TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_ROOT_MANIFEST_FIELDS = frozenset(
    {
        "created_at_utc",
        "databases",
        "directories",
        "excluded_roots",
        "external_reprovisioning",
        "files",
        "format",
        "included_roots",
        "recreated_empty_roots",
        "release",
    }
)
_RELEASE_FIELDS = frozenset({"compatibility_lock_sha256", "core_version"})
_DIRECTORY_FIELDS = frozenset({"mode", "path"})
_FILE_FIELDS = frozenset({"mode", "path", "sha256", "size_bytes"})
_DATABASE_FIELDS = frozenset({"kind", "migration_ledger", "path", "plugin_id"})
_CORE_MIGRATION_FIELDS = frozenset({"applied_at", "checksum", "name", "version"})
_PLUGIN_MIGRATION_FIELDS = frozenset(
    {
        "applied_at",
        "checksum",
        "manifest_digest",
        "migration_path",
        "name",
        "plugin_id",
        "plugin_version",
        "sequence",
    }
)


def build_manifest_bytes(
    *,
    created_at_utc: str,
    core_version: str,
    compatibility_lock_sha256: str | None,
    directories: Sequence[SnapshotDirectoryEntry],
    files: Sequence[SnapshotFileEntry],
    databases: Sequence[SnapshotDatabaseEntry],
) -> bytes:
    manifest = {
        "created_at_utc": created_at_utc,
        "databases": [_database_payload(entry) for entry in databases],
        "directories": [
            {"mode": _format_mode(entry.mode), "path": entry.path} for entry in directories
        ],
        "excluded_roots": list(EXCLUDED_HOME_ROOTS),
        "external_reprovisioning": list(EXTERNAL_REPROVISIONING),
        "files": [
            {
                "mode": _format_mode(entry.mode),
                "path": entry.path,
                "sha256": entry.sha256,
                "size_bytes": entry.size_bytes,
            }
            for entry in files
        ],
        "format": SNAPSHOT_FORMAT,
        "included_roots": list(INCLUDED_HOME_ROOTS),
        "recreated_empty_roots": list(RECREATED_EMPTY_HOME_ROOTS),
        "release": {
            "compatibility_lock_sha256": compatibility_lock_sha256,
            "core_version": core_version,
        },
    }
    encoded = _canonical_json_bytes(manifest)
    parse_manifest(encoded, snapshot_path=Path("/manifest-validation"))
    return encoded


def parse_manifest(manifest_bytes: bytes, *, snapshot_path: Path) -> NodeSnapshotInspection:
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise NodeSnapshotError("snapshot manifest exceeds its size limit.")
    try:
        value = json.loads(manifest_bytes, object_pairs_hook=_reject_duplicate_json_keys)
        canonical_bytes = _canonical_json_bytes(value)
    except (TypeError, UnicodeError, ValueError) as exc:
        raise NodeSnapshotError("snapshot manifest is not valid canonical JSON.") from exc
    if type(value) is not dict or canonical_bytes != manifest_bytes:
        raise NodeSnapshotError("snapshot manifest is not canonical JSON.")
    _require_exact_fields(value, _ROOT_MANIFEST_FIELDS, "snapshot manifest")
    if value["format"] != SNAPSHOT_FORMAT:
        raise NodeSnapshotError("snapshot format is unsupported.")
    if value["included_roots"] != list(INCLUDED_HOME_ROOTS):
        raise NodeSnapshotError("snapshot included-root policy is invalid.")
    if value["excluded_roots"] != list(EXCLUDED_HOME_ROOTS):
        raise NodeSnapshotError("snapshot excluded-root policy is invalid.")
    if value["recreated_empty_roots"] != list(RECREATED_EMPTY_HOME_ROOTS):
        raise NodeSnapshotError("snapshot empty-root policy is invalid.")
    if value["external_reprovisioning"] != list(EXTERNAL_REPROVISIONING):
        raise NodeSnapshotError("snapshot external-reprovisioning policy is invalid.")

    created_at_utc = value["created_at_utc"]
    if type(created_at_utc) is not str or _UTC_TIMESTAMP_PATTERN.fullmatch(created_at_utc) is None:
        raise NodeSnapshotError("snapshot creation timestamp is invalid.")
    release = value["release"]
    if type(release) is not dict:
        raise NodeSnapshotError("snapshot release coordinates are invalid.")
    _require_exact_fields(release, _RELEASE_FIELDS, "snapshot release coordinates")
    core_version = _required_nonempty_string(release["core_version"])
    compatibility_digest = release["compatibility_lock_sha256"]
    if compatibility_digest is not None and not _is_sha256(compatibility_digest):
        raise NodeSnapshotError("snapshot compatibility-lock digest is invalid.")

    directories = _parse_directory_entries(value["directories"])
    files = _parse_file_entries(value["files"])
    databases = _parse_database_entries(value["databases"])
    _validate_manifest_tree(directories, files)
    return NodeSnapshotInspection(
        snapshot_path=snapshot_path,
        created_at_utc=created_at_utc,
        core_version=core_version,
        compatibility_lock_sha256=compatibility_digest,
        directories=directories,
        files=files,
        databases=databases,
    )


def _parse_directory_entries(value: Any) -> tuple[SnapshotDirectoryEntry, ...]:
    if type(value) is not list or len(value) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot directory inventory is invalid.")
    entries = []
    for item in value:
        if type(item) is not dict:
            raise NodeSnapshotError("snapshot directory entry is invalid.")
        _require_exact_fields(item, _DIRECTORY_FIELDS, "snapshot directory entry")
        entries.append(
            SnapshotDirectoryEntry(
                path=_validate_manifest_path(item["path"]),
                mode=_parse_mode(item["mode"], directory=True),
            )
        )
    result = tuple(entries)
    if result != tuple(sorted(result, key=lambda entry: entry.path)):
        raise NodeSnapshotError("snapshot directories are not canonically ordered.")
    if len({entry.path for entry in result}) != len(result):
        raise NodeSnapshotError("snapshot directory inventory contains duplicates.")
    return result


def _parse_file_entries(value: Any) -> tuple[SnapshotFileEntry, ...]:
    if type(value) is not list or len(value) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot file inventory is invalid.")
    entries = []
    for item in value:
        if type(item) is not dict:
            raise NodeSnapshotError("snapshot file entry is invalid.")
        _require_exact_fields(item, _FILE_FIELDS, "snapshot file entry")
        size_bytes = item["size_bytes"]
        if type(size_bytes) is not int or size_bytes < 0:
            raise NodeSnapshotError("snapshot file size is invalid.")
        digest = item["sha256"]
        if not _is_sha256(digest):
            raise NodeSnapshotError("snapshot file digest is invalid.")
        entries.append(
            SnapshotFileEntry(
                path=_validate_manifest_path(item["path"]),
                size_bytes=size_bytes,
                mode=_parse_mode(item["mode"], directory=False),
                sha256=digest,
            )
        )
    result = tuple(entries)
    if result != tuple(sorted(result, key=lambda entry: entry.path)):
        raise NodeSnapshotError("snapshot files are not canonically ordered.")
    if len({entry.path for entry in result}) != len(result):
        raise NodeSnapshotError("snapshot file inventory contains duplicates.")
    return result


def _parse_database_entries(value: Any) -> tuple[SnapshotDatabaseEntry, ...]:
    if type(value) is not list or len(value) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot database inventory is invalid.")
    entries = []
    for item in value:
        if type(item) is not dict:
            raise NodeSnapshotError("snapshot database entry is invalid.")
        _require_exact_fields(item, _DATABASE_FIELDS, "snapshot database entry")
        path = _validate_manifest_path(item["path"])
        kind = item["kind"]
        plugin_id = item["plugin_id"]
        if kind == "core":
            if path != CORE_DATABASE_RELATIVE_PATH or plugin_id is not None:
                raise NodeSnapshotError("Core database manifest identity is invalid.")
            ledger = _parse_migration_ledger(item["migration_ledger"], kind="core")
        elif kind == "plugin":
            match = PLUGIN_DATABASE_RELATIVE_PATH_PATTERN.fullmatch(path)
            if match is None or plugin_id != match.group(1):
                raise NodeSnapshotError("plugin database manifest identity is invalid.")
            ledger = _parse_migration_ledger(item["migration_ledger"], kind="plugin")
            if any(row["plugin_id"] != plugin_id for row in ledger):
                raise NodeSnapshotError("plugin migration manifest ownership is invalid.")
        else:
            raise NodeSnapshotError("snapshot database kind is invalid.")
        entries.append(
            SnapshotDatabaseEntry(
                path=path,
                kind=kind,
                plugin_id=plugin_id,
                migration_ledger=ledger,
            )
        )
    result = tuple(entries)
    if result != tuple(sorted(result, key=lambda entry: entry.path)):
        raise NodeSnapshotError("snapshot databases are not canonically ordered.")
    if not result or result[0].path != CORE_DATABASE_RELATIVE_PATH:
        raise NodeSnapshotError("snapshot Core database entry is missing.")
    if len({entry.path for entry in result}) != len(result):
        raise NodeSnapshotError("snapshot database inventory contains duplicates.")
    return result


def _parse_migration_ledger(value: Any, *, kind: str) -> tuple[dict[str, object], ...]:
    if type(value) is not list or not value or len(value) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot migration ledger is invalid.")
    expected_fields = _CORE_MIGRATION_FIELDS if kind == "core" else _PLUGIN_MIGRATION_FIELDS
    ledger: list[dict[str, object]] = []
    for row in value:
        if type(row) is not dict:
            raise NodeSnapshotError("snapshot migration row is invalid.")
        _require_exact_fields(row, expected_fields, "snapshot migration row")
        parsed = {name: row[name] for name in sorted(expected_fields)}
        for name, field_value in parsed.items():
            if name == "sequence":
                _required_positive_integer(field_value)
            else:
                _required_nonempty_string(field_value)
        ledger.append(parsed)
    if kind == "core":
        versions = tuple(str(row["version"]) for row in ledger)
        if versions != tuple(sorted(versions)) or len(set(versions)) != len(versions):
            raise NodeSnapshotError("Core migration ledger order is invalid.")
    else:
        sequences = tuple(int(row["sequence"]) for row in ledger)
        if sequences != tuple(range(1, len(sequences) + 1)):
            raise NodeSnapshotError("plugin migration ledger sequence is invalid.")
    return tuple(ledger)


def _validate_manifest_tree(
    directories: Sequence[SnapshotDirectoryEntry],
    files: Sequence[SnapshotFileEntry],
) -> None:
    if len(directories) + len(files) > MAX_INVENTORY_ENTRIES:
        raise NodeSnapshotError("snapshot inventory exceeds its entry limit.")
    directory_paths = frozenset(entry.path for entry in directories)
    file_paths = frozenset(entry.path for entry in files)
    required_roots = frozenset((*REQUIRED_INCLUDED_HOME_ROOTS, *RECREATED_EMPTY_HOME_ROOTS))
    allowed_roots = frozenset((*INCLUDED_HOME_ROOTS, *RECREATED_EMPTY_HOME_ROOTS))
    if not required_roots.issubset(directory_paths):
        raise NodeSnapshotError("snapshot payload is missing a required home root.")
    if directory_paths & file_paths:
        raise NodeSnapshotError("snapshot path is both a file and a directory.")
    if any(PurePosixPath(path).parent == PurePosixPath(".") for path in file_paths):
        raise NodeSnapshotError("snapshot home roots must be directories.")
    for path in (*directory_paths, *file_paths):
        if PurePosixPath(path).parts[0] not in allowed_roots:
            raise NodeSnapshotError("snapshot payload contains an unclassified home root.")
        parent = PurePosixPath(path).parent.as_posix()
        if parent != "." and parent not in directory_paths:
            raise NodeSnapshotError("snapshot inventory has a missing parent directory.")
    for root in RECREATED_EMPTY_HOME_ROOTS:
        if any(path.startswith(root + "/") for path in (*directory_paths, *file_paths)):
            raise NodeSnapshotError("snapshot includes excluded home content.")


def _validate_manifest_path(value: Any) -> str:
    if type(value) is not str:
        raise NodeSnapshotError("snapshot manifest path is invalid.")
    pure = PurePosixPath(value)
    if pure.is_absolute() or pure.as_posix() != value:
        raise NodeSnapshotError("snapshot manifest path is not canonical.")
    return _relative_path(pure.parts)


def _relative_path(components: Sequence[str]) -> str:
    if not components or len(components) > _MAX_RELATIVE_PATH_DEPTH:
        raise NodeSnapshotError("snapshot path depth is invalid.")
    for component in components:
        if (
            type(component) is not str
            or not component
            or component in {".", ".."}
            or "/" in component
            or "\x00" in component
        ):
            raise NodeSnapshotError("snapshot path component is invalid.")
    value = "/".join(components)
    try:
        encoded_value = value.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise NodeSnapshotError("snapshot path component is not valid UTF-8.") from exc
    if len(encoded_value) > _MAX_RELATIVE_PATH_BYTES:
        raise NodeSnapshotError("snapshot relative path is too long.")
    return value


def _database_payload(entry: SnapshotDatabaseEntry) -> dict[str, object]:
    return {
        "kind": entry.kind,
        "migration_ledger": list(entry.migration_ledger),
        "path": entry.path,
        "plugin_id": entry.plugin_id,
    }


def _canonical_json_bytes(value: Mapping[str, object] | dict[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
    ).encode("utf-8")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _require_exact_fields(value: Mapping[str, object], expected: frozenset[str], name: str) -> None:
    if frozenset(value) != expected:
        raise NodeSnapshotError(f"{name} has unexpected or missing fields.")


def _format_mode(value: int) -> str:
    if type(value) is not int or not 0 <= value <= 0o700:
        raise NodeSnapshotError("snapshot mode is invalid.")
    return f"{value:04o}"


def _parse_mode(value: Any, *, directory: bool) -> int:
    if type(value) is not str or re.fullmatch(r"0[0-7]{3}", value) is None:
        raise NodeSnapshotError("snapshot mode is invalid.")
    mode = int(value, 8)
    if mode & 0o077:
        raise NodeSnapshotError("snapshot entry grants group or other access.")
    required = 0o500 if directory else 0o400
    if (mode & required) != required:
        raise NodeSnapshotError("snapshot entry mode lacks required owner access.")
    return mode


def _required_nonempty_string(value: Any) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise NodeSnapshotError("snapshot metadata string is invalid.")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise NodeSnapshotError("snapshot metadata string is not valid UTF-8.") from exc
    return value


def _required_positive_integer(value: Any) -> int:
    if type(value) is not int or value < 1:
        raise NodeSnapshotError("snapshot metadata integer is invalid.")
    return value


def _is_sha256(value: Any) -> bool:
    return type(value) is str and _SHA256_PATTERN.fullmatch(value) is not None
