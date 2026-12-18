from __future__ import annotations

import json
import ntpath
import os
import stat
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.services.extensions.plugins.manifest_loader import validate_plugin_manifest

MAX_PLUGIN_MANIFEST_BYTES = 262_144
MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES = 128
# Discovery visits every manifest in both source and activation phases. Keep
# room for the current 65-plugin catalog and its two pure validation results;
# a smaller cyclic LRU working set otherwise misses on every repeated scan.
MAX_CACHED_MANIFEST_VALIDATIONS = 256


def source_path_for_io(path: Path) -> Path:
    """Use extended Win32 I/O only for ordinary, absolute local-drive paths."""
    if os.name != "nt" or not path.is_absolute():
        return path
    drive = path.drive
    if len(drive) != 2 or drive[1] != ":" or not drive[0].isascii() or not drive[0].isalpha():
        return path
    if any(part == ".." or ntpath.isreserved(part) for part in path.parts[1:]):
        return path
    return Path("\\\\?\\" + str(path))


def resolve_source_path(path: Path) -> Path:
    io_path = source_path_for_io(path)
    resolved = io_path.resolve(strict=True)
    if io_path == path:
        return resolved
    # Keep existing receipt and lifecycle identities in ordinary DOS form.
    # A reparse target cannot translate a generated local path into another namespace.
    ordinary = Path(str(resolved).removeprefix("\\\\?\\"))
    extended = source_path_for_io(ordinary)
    if extended == ordinary or resolved not in (ordinary, extended):
        raise OSError("source path does not resolve to an ordinary local drive path")
    return ordinary


def load_plugin_manifest(
    path: str | Path,
    *,
    phase: ManifestValidationPhase = ManifestValidationPhase.ACTIVATION,
) -> PluginManifest:
    manifest_path = Path(path)
    # Always reopen and read the stable bounded file. Only the pure validation
    # result is reused, keyed by exact contents and validation phase, never stat
    # metadata, a path, activation, permissions, or a runtime generation.
    raw_manifest = _read_bounded_regular_manifest(source_path_for_io(manifest_path))
    return parse_plugin_manifest(raw_manifest, phase=phase)


def parse_plugin_manifest(raw_manifest: bytes, *, phase: ManifestValidationPhase) -> PluginManifest:
    """Validate an inert declaration from exact bytes, including the file reader's limits."""
    if len(raw_manifest) > MAX_PLUGIN_MANIFEST_BYTES:
        raise PluginManifestValidationError(
            f"plugin manifest must not exceed {MAX_PLUGIN_MANIFEST_BYTES} bytes."
        )
    result = _validated_manifest(raw_manifest, phase)
    if isinstance(result, str):
        raise PluginManifestValidationError(result)
    return result


@lru_cache(maxsize=MAX_CACHED_MANIFEST_VALIDATIONS, typed=True)
def _validated_manifest(
    raw_manifest: bytes, phase: ManifestValidationPhase
) -> PluginManifest | str:
    """Memoize pure declarations or failure text, never exceptions or live authority."""
    try:
        return _decode_and_validate_manifest(raw_manifest, phase)
    except PluginManifestValidationError as exc:
        return str(exc)


def _decode_and_validate_manifest(
    raw_manifest: bytes, phase: ManifestValidationPhase
) -> PluginManifest:
    try:
        value = json.loads(
            raw_manifest.decode("utf-8"),
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_bounded_json_integer,
            parse_float=_parse_bounded_json_float,
            parse_constant=_reject_json_constant,
        )
    except PluginManifestValidationError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    try:
        value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("plugin manifest must be a JSON object.")

    return validate_plugin_manifest(value, phase=phase)


def _read_bounded_regular_manifest(
    manifest_path: Path, *, inspected: os.stat_result | None = None
) -> bytes:
    before = inspected if inspected is not None else os.stat(manifest_path, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise PluginManifestValidationError("plugin manifest must be a regular file.")

    flags = os.O_RDONLY
    for optional_flag in ("O_CLOEXEC", "O_NONBLOCK", "O_NOFOLLOW", "O_BINARY"):
        flags |= getattr(os, optional_flag, 0)
    descriptor = os.open(manifest_path, flags)
    try:
        opened = os.fstat(descriptor)
        if inspected is not None and opened.st_nlink != inspected.st_nlink:
            raise PluginManifestValidationError("plugin manifest link count changed.")
        if not stat.S_ISREG(opened.st_mode) or _manifest_file_fingerprint(
            opened, compare_path=True
        ) != _manifest_file_fingerprint(before, compare_path=True):
            raise PluginManifestValidationError("plugin manifest must be a stable regular file.")
        with os.fdopen(descriptor, "rb", closefd=False) as manifest_file:
            raw_manifest = manifest_file.read(MAX_PLUGIN_MANIFEST_BYTES + 1)
        after = os.fstat(descriptor)
        if _manifest_file_fingerprint(after) != _manifest_file_fingerprint(opened):
            raise PluginManifestValidationError("plugin manifest must be a stable regular file.")
        return raw_manifest
    finally:
        os.close(descriptor)


def _manifest_file_fingerprint(
    value: os.stat_result, *, compare_path: bool = False
) -> tuple[int, int, int, int, int, int]:
    # CPython Windows stat(path) exposes creation time as ctime, while
    # fstat(fd) exposes change time (cpython#157671). Compare birth time across
    # those APIs, but retain change-time checks on the same descriptor around
    # the read. File identity, mode, size and mtime are checked in both cases.
    change_time = value.st_birthtime_ns if os.name == "nt" and compare_path else value.st_ctime_ns
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_size,
        value.st_mtime_ns,
        change_time,
    )


def _parse_bounded_json_integer(token: str) -> int:
    _require_bounded_numeric_token(token)
    return int(token)


def _parse_bounded_json_float(token: str) -> float:
    _require_bounded_numeric_token(token)
    return float(token)


def _require_bounded_numeric_token(token: str) -> None:
    if len(token) > MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES:
        raise ValueError("JSON numeric token exceeds the plugin manifest limit.")


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"JSON constant is not supported: {token}.")
