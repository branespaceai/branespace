"""Bounded canonical JSON, schema, digest, and path primitives for release tools."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

MAX_RELEASE_FILE_BYTES = 128 * 1024 * 1024
SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


class CompatibilityLockError(RuntimeError):
    """Raised with content-safe context when release coordinates are invalid."""


def canonical_json_bytes(value: object) -> bytes:
    """Encode one value using the project's scalar-only canonical JSON profile."""

    _reject_non_scalar_json(value, path="$", seen=set())
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise CompatibilityLockError("compatibility lock is not canonical JSON") from exc


def validate_schema_value(
    value: object,
    *,
    schema: Mapping[str, object],
    root: Mapping[str, object],
    path: str,
    depth: int,
) -> None:
    if depth > 64:
        raise CompatibilityLockError("compatibility lock schema nesting is excessive")
    all_of = schema.get("allOf", [])
    if type(all_of) is not list or any(type(item) is not dict for item in all_of):
        raise CompatibilityLockError("compatibility lock schema composition is invalid")
    for item in all_of:
        validate_schema_value(value, schema=item, root=root, path=path, depth=depth + 1)
    if "oneOf" in schema:
        choices = schema["oneOf"]
        if (
            type(choices) is not list
            or not choices
            or any(type(item) is not dict for item in choices)
        ):
            raise CompatibilityLockError("compatibility lock schema alternatives are invalid")
        matches = 0
        for choice in choices:
            try:
                validate_schema_value(value, schema=choice, root=root, path=path, depth=depth + 1)
            except CompatibilityLockError:
                continue
            matches += 1
        if matches != 1:
            raise CompatibilityLockError(f"{path} must match exactly one release alternative")
    reference = schema.get("$ref")
    if reference is not None:
        if type(reference) is not str or not reference.startswith("#/$defs/"):
            raise CompatibilityLockError("compatibility lock schema reference is invalid")
        definitions = mapping(root.get("$defs"), path="$defs")
        target = definitions.get(reference.removeprefix("#/$defs/"))
        if type(target) is not dict:
            raise CompatibilityLockError("compatibility lock schema reference is missing")
        validate_schema_value(value, schema=target, root=root, path=path, depth=depth + 1)
        return
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        raise CompatibilityLockError(f"{path} does not match the release contract")
    expected_type = schema.get("type")
    if expected_type == "object":
        if type(value) is not dict:
            raise CompatibilityLockError(f"{path} must be an object")
        properties = mapping(schema.get("properties", {}), path=f"{path}.properties")
        required = schema.get("required", [])
        if (
            type(required) is not list
            or any(type(item) is not str for item in required)
            or len(required) != len(set(required))
        ):
            raise CompatibilityLockError("compatibility lock schema requirements are invalid")
        if set(required) - set(value):
            raise CompatibilityLockError(f"{path} is missing required release fields")
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            raise CompatibilityLockError(f"{path} contains unknown release fields")
        for name, child in value.items():
            child_schema = properties.get(name)
            if child_schema is not None:
                if type(child_schema) is not dict:
                    raise CompatibilityLockError("compatibility lock schema is malformed")
                validate_schema_value(
                    child,
                    schema=child_schema,
                    root=root,
                    path=f"{path}.{name}",
                    depth=depth + 1,
                )
    elif expected_type == "string":
        if type(value) is not str:
            raise CompatibilityLockError(f"{path} must be a string")
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if type(minimum) is int and len(value) < minimum:
            raise CompatibilityLockError(f"{path} is too short")
        if type(maximum) is int and len(value) > maximum:
            raise CompatibilityLockError(f"{path} is too long")
        pattern = schema.get("pattern")
        if type(pattern) is str and re.fullmatch(pattern, value) is None:
            raise CompatibilityLockError(f"{path} has an invalid release spelling")
    elif expected_type == "integer":
        if type(value) is not int:
            raise CompatibilityLockError(f"{path} must be an integer")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if type(minimum) is int and value < minimum:
            raise CompatibilityLockError(f"{path} is below its release minimum")
        if type(maximum) is int and value > maximum:
            raise CompatibilityLockError(f"{path} exceeds its release maximum")
    elif expected_type is not None:
        raise CompatibilityLockError("compatibility lock schema uses an unsupported type")


def parse_json_object(raw: bytes, *, label: str) -> dict[str, object]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, CompatibilityLockError) as exc:
        raise CompatibilityLockError(f"{label} is not strict JSON") from exc
    if type(value) is not dict:
        raise CompatibilityLockError(f"{label} must be one JSON object")
    _reject_non_scalar_json(value, path="$", seen=set())
    return value


def safe_relative_path(value: object) -> str:
    if type(value) is not str:
        raise CompatibilityLockError("release bundle path must be text")
    try:
        value.encode("ascii")
    except UnicodeError as exc:
        raise CompatibilityLockError("release bundle path must be canonical ASCII") from exc
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or "\0" in value
        or "\\" in value
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise CompatibilityLockError("release bundle path is unsafe")
    return value


def read_regular_file(path: Path, *, label: str) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size < 0
            or before.st_size > MAX_RELEASE_FILE_BYTES
        ):
            raise CompatibilityLockError(f"{label} is not a private regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            contents = stream.read(MAX_RELEASE_FILE_BYTES + 1)
        after = os.fstat(descriptor)
        identity_before = (
            before.st_dev,
            before.st_ino,
            before.st_mode,
            before.st_nlink,
            before.st_size,
            before.st_mtime_ns,
        )
        identity_after = (
            after.st_dev,
            after.st_ino,
            after.st_mode,
            after.st_nlink,
            after.st_size,
            after.st_mtime_ns,
        )
        if len(contents) > MAX_RELEASE_FILE_BYTES or identity_before != identity_after:
            raise CompatibilityLockError(f"{label} changed during verification")
        return contents
    except OSError as exc:
        raise CompatibilityLockError(f"{label} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def mapping(value: object, *, path: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise CompatibilityLockError(f"{path} must be an object")
    return value


def sha256_bytes(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def strip_sha256(value: object) -> str:
    if type(value) is not str or SHA256_PATTERN.fullmatch(value) is None:
        raise CompatibilityLockError("release digest is not canonical SHA-256")
    return value.removeprefix("sha256:")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise CompatibilityLockError("JSON object contains a duplicate key")
        value[key] = item
    return value


def _reject_non_scalar_json(value: object, *, path: str, seen: set[int]) -> None:
    if value is None or type(value) in {bool, int}:
        if type(value) is int and not -(2**63) <= value <= 2**63 - 1:
            raise CompatibilityLockError(f"{path} integer is outside signed 64-bit range")
        return
    if type(value) is str:
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise CompatibilityLockError(f"{path} contains a lone surrogate")
        return
    if type(value) not in {dict, list} or id(value) in seen:
        raise CompatibilityLockError(f"{path} is not canonical JSON data")
    seen.add(id(value))
    if type(value) is list:
        for index, item in enumerate(value):
            _reject_non_scalar_json(item, path=f"{path}[{index}]", seen=seen)
    else:
        for key, item in value.items():
            if type(key) is not str:
                raise CompatibilityLockError(f"{path} contains a non-string key")
            _reject_non_scalar_json(key, path=f"{path}.<key>", seen=seen)
            _reject_non_scalar_json(item, path=f"{path}.{key}", seen=seen)
    seen.remove(id(value))
