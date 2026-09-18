"""Fixed clean-source package inputs for Web Shell artifact construction."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MAX_SOURCE_PACKAGE_FILE_BYTES = 16 * 1024 * 1024
PACKAGE_JSON_LOGICAL_PATH = "shell/web/package.json"
PACKAGE_LOCK_LOGICAL_PATH = "shell/web/package-lock.json"


class ArtifactSourceError(RuntimeError):
    """The fixed Web Shell package sources are unsafe or mutually inconsistent."""


@dataclass(frozen=True, slots=True)
class SourcePackageInputs:
    package_json: bytes
    package_lock: bytes


def capture_source_package_inputs(repository: Path) -> SourcePackageInputs:
    """Capture exact fixed source members and validate package/lock root identity."""

    try:
        if repository.resolve(strict=True) != repository:
            raise ArtifactSourceError("Web Shell source repository path is not canonical")
    except OSError as exc:
        raise ArtifactSourceError("Web Shell source repository is unavailable") from exc
    package_json_path = repository / PACKAGE_JSON_LOGICAL_PATH
    package_lock_path = repository / PACKAGE_LOCK_LOGICAL_PATH
    package_json = _capture_regular(package_json_path, role="Web Shell package.json")
    package_lock = _capture_regular(package_lock_path, role="Web Shell package-lock.json")
    return validate_source_package_input_bytes(package_json, package_lock)


def validate_source_package_input_bytes(
    package_json: bytes,
    package_lock: bytes,
) -> SourcePackageInputs:
    """Validate exact already-captured package source bytes."""

    if type(package_json) is not bytes or type(package_lock) is not bytes:
        raise ArtifactSourceError("Web Shell package source captures are invalid")
    package_value = _strict_object(package_json, role="Web Shell package.json")
    lock_value = _strict_object(package_lock, role="Web Shell package-lock.json")
    _validate_package_and_lock(package_value, lock_value)
    return SourcePackageInputs(package_json=package_json, package_lock=package_lock)


def _capture_regular(path: Path, *, role: str) -> bytes:
    from tools.web_shell.legal.web_shell_legal_support import LegalInputError, capture_regular_file

    try:
        return capture_regular_file(
            path,
            role=role,
            maximum=MAX_SOURCE_PACKAGE_FILE_BYTES,
        )
    except LegalInputError as exc:
        raise ArtifactSourceError(f"{role} is unsafe or unavailable") from exc


def _strict_object(contents: bytes, *, role: str) -> dict[str, object]:
    def pairs(values: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in values:
            if key in result:
                raise ArtifactSourceError(f"{role} contains a duplicate JSON key")
            result[key] = value
        return result

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(
                ArtifactSourceError(f"{role} contains an invalid number: {value}")
            ),
            parse_float=lambda value: (_ for _ in ()).throw(
                ArtifactSourceError(f"{role} contains an unsupported float: {value}")
            ),
        )
    except (RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactSourceError(f"{role} is not strict UTF-8 JSON") from exc
    if type(value) is not dict:
        raise ArtifactSourceError(f"{role} must be a JSON object")
    return value


def _validate_package_and_lock(
    package: dict[str, object],
    lock: dict[str, object],
) -> None:
    if package.get("private") is not True or package.get("type") != "module":
        raise ArtifactSourceError("Web Shell package.json is not the private ESM package")
    if package.get("license") != "AGPL-3.0-only":
        raise ArtifactSourceError("Web Shell package.json license is not AGPL-3.0-only")
    name = _canonical_string(package.get("name"), role="package name")
    version = _canonical_string(package.get("version"), role="package version")
    if lock.get("lockfileVersion") != 3 or lock.get("requires") is not True:
        raise ArtifactSourceError("Web Shell package lock must be exact npm lockfile v3")
    packages = lock.get("packages")
    if type(packages) is not dict or type(packages.get("")) is not dict:
        raise ArtifactSourceError("Web Shell package lock root is missing")
    root = packages[""]
    if root.get("name") != name or root.get("version") != version:
        raise ArtifactSourceError("Web Shell package and lock root identities differ")
    if root.get("license") != package["license"]:
        raise ArtifactSourceError("Web Shell package and lock root licenses differ")
    for field in ("dependencies", "devDependencies", "optionalDependencies"):
        package_dependencies = _dependency_mapping(package.get(field, {}), role=field)
        lock_dependencies = _dependency_mapping(root.get(field, {}), role=f"lock {field}")
        if package_dependencies != lock_dependencies:
            raise ArtifactSourceError(f"Web Shell package and lock {field} differ")


def _dependency_mapping(value: object, *, role: str) -> dict[str, str]:
    if type(value) is not dict:
        raise ArtifactSourceError(f"Web Shell {role} must be an object")
    result: dict[str, str] = {}
    for name, version in value.items():
        result[_canonical_string(name, role=f"{role} name")] = _canonical_string(
            version,
            role=f"{role} version",
        )
    return result


def _canonical_string(value: object, *, role: str) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 512
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ArtifactSourceError(f"Web Shell {role} is invalid")
    return value
