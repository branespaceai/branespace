from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

RUNTIME_ARTIFACT_REVISION_PROTOCOL = "branespace.plugin_runtime_artifact_revision.v1"
PROVIDER_RUNTIME_ARTIFACT_DIGEST_PROTOCOL = "branespace.provider_runtime_artifact_digest.v1"

MAX_RUNTIME_ARTIFACT_PATHS = 4_096
MAX_RUNTIME_ARTIFACT_PATH_DEPTH = 16
MAX_RUNTIME_ARTIFACT_PATH_BYTES = 1_024
MAX_RUNTIME_ARTIFACT_PATH_COMPONENT_BYTES = 255
MAX_RUNTIME_ARTIFACT_FILE_BYTES = 16_777_216
MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES = 67_108_864

_PLUGIN_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class RuntimeArtifactValidationError(ValueError):
    """Raised when a runtime artifact declaration or revision is malformed."""


@dataclass(frozen=True, slots=True)
class RuntimeArtifactFile:
    path: str
    executable: bool
    size_bytes: int
    content_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", validate_runtime_artifact_path(self.path))
        if type(self.executable) is not bool:
            raise RuntimeArtifactValidationError("artifact executable must be a boolean.")
        if (
            type(self.size_bytes) is not int
            or not 0 <= self.size_bytes <= MAX_RUNTIME_ARTIFACT_FILE_BYTES
        ):
            raise RuntimeArtifactValidationError(
                f"artifact size_bytes must be an integer from 0 through "
                f"{MAX_RUNTIME_ARTIFACT_FILE_BYTES}."
            )
        object.__setattr__(
            self,
            "content_digest",
            validate_runtime_artifact_digest(self.content_digest, field_name="content_digest"),
        )

    def canonical_value(self) -> dict[str, str | bool | int]:
        return {
            "path": self.path,
            "executable": self.executable,
            "size_bytes": self.size_bytes,
            "content_digest": self.content_digest,
        }


def validate_runtime_artifact_paths(value: Any) -> tuple[str, ...]:
    """Validate and freeze one manifest runtime-artifact path list."""

    if not _is_supported_sequence(value):
        raise RuntimeArtifactValidationError("runtime_artifacts must be a list.")

    normalized: list[str] = []
    seen: set[str] = set()
    try:
        iterator = iter(value)
        for index, path in enumerate(iterator, start=1):
            if index > MAX_RUNTIME_ARTIFACT_PATHS:
                raise RuntimeArtifactValidationError(
                    f"runtime_artifacts must contain at most {MAX_RUNTIME_ARTIFACT_PATHS} paths."
                )
            validated_path = validate_runtime_artifact_path(path)
            if validated_path in seen:
                raise RuntimeArtifactValidationError(
                    "runtime_artifacts must not contain duplicate paths."
                )
            seen.add(validated_path)
            normalized.append(validated_path)
    except RuntimeArtifactValidationError:
        raise
    except Exception as exc:
        raise RuntimeArtifactValidationError("runtime_artifacts could not be read.") from exc
    return tuple(sorted(normalized))


def validate_runtime_artifact_path(value: Any) -> str:
    if not isinstance(value, str):
        raise RuntimeArtifactValidationError("runtime artifact paths must be strings.")
    path = value if type(value) is str else str.__str__(value)
    if type(path) is not str or not path:
        raise RuntimeArtifactValidationError("runtime artifact paths must not be empty.")

    path_bytes = 0
    component_bytes = 0
    component_characters: list[str] = []
    depth = 0
    for character in str.__iter__(path):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise RuntimeArtifactValidationError(
                "runtime artifact paths must contain only Unicode scalar values."
            )
        if character == "\\":
            raise RuntimeArtifactValidationError(
                "runtime artifact paths must not contain backslashes."
            )
        if character == "\x00":
            raise RuntimeArtifactValidationError("runtime artifact paths must not contain NUL.")

        width = _unicode_scalar_utf8_width(code_point)
        path_bytes += width
        if path_bytes > MAX_RUNTIME_ARTIFACT_PATH_BYTES:
            raise RuntimeArtifactValidationError(
                f"runtime artifact paths must not exceed {MAX_RUNTIME_ARTIFACT_PATH_BYTES} UTF-8 bytes."
            )

        if character == "/":
            _validate_path_component(component_characters)
            depth += 1
            if depth > MAX_RUNTIME_ARTIFACT_PATH_DEPTH:
                raise RuntimeArtifactValidationError(
                    f"runtime artifact paths must not exceed {MAX_RUNTIME_ARTIFACT_PATH_DEPTH} segments."
                )
            component_characters.clear()
            component_bytes = 0
            continue

        component_characters.append(character)
        component_bytes += width
        if component_bytes > MAX_RUNTIME_ARTIFACT_PATH_COMPONENT_BYTES:
            raise RuntimeArtifactValidationError(
                "runtime artifact path components must not exceed "
                f"{MAX_RUNTIME_ARTIFACT_PATH_COMPONENT_BYTES} UTF-8 bytes."
            )

    _validate_path_component(component_characters)
    depth += 1
    if depth > MAX_RUNTIME_ARTIFACT_PATH_DEPTH:
        raise RuntimeArtifactValidationError(
            f"runtime artifact paths must not exceed {MAX_RUNTIME_ARTIFACT_PATH_DEPTH} segments."
        )
    return path


def normalize_runtime_artifact_files(value: Any) -> tuple[RuntimeArtifactFile, ...]:
    if not _is_supported_sequence(value):
        raise RuntimeArtifactValidationError("artifacts must be a list.")

    artifacts: list[RuntimeArtifactFile] = []
    seen_paths: set[str] = set()
    aggregate_bytes = 0
    try:
        iterator = iter(value)
        for index, artifact in enumerate(iterator, start=1):
            if index > MAX_RUNTIME_ARTIFACT_PATHS:
                raise RuntimeArtifactValidationError(
                    f"artifacts must contain at most {MAX_RUNTIME_ARTIFACT_PATHS} files."
                )
            if type(artifact) is not RuntimeArtifactFile:
                raise RuntimeArtifactValidationError(
                    "artifacts must contain RuntimeArtifactFile values."
                )
            if artifact.path in seen_paths:
                raise RuntimeArtifactValidationError("artifacts must not contain duplicate paths.")
            seen_paths.add(artifact.path)
            aggregate_bytes += artifact.size_bytes
            if aggregate_bytes > MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES:
                raise RuntimeArtifactValidationError(
                    "artifact aggregate size must not exceed "
                    f"{MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES} bytes."
                )
            artifacts.append(artifact)
    except RuntimeArtifactValidationError:
        raise
    except Exception as exc:
        raise RuntimeArtifactValidationError("artifacts could not be read.") from exc
    return tuple(sorted(artifacts, key=lambda artifact: artifact.path))


def derive_runtime_artifact_revision(
    *,
    plugin_id: str,
    artifacts: Sequence[RuntimeArtifactFile],
) -> str:
    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_artifacts = normalize_runtime_artifact_files(artifacts)
    if not normalized_artifacts:
        raise RuntimeArtifactValidationError(
            "at least one artifact is required to derive a runtime artifact revision."
        )
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": RUNTIME_ARTIFACT_REVISION_PROTOCOL,
        "plugin_id": normalized_plugin_id,
        "artifacts": [artifact.canonical_value() for artifact in normalized_artifacts],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def derive_provider_runtime_artifact_digest(
    *,
    plugin_id: str,
    provider_id: str,
    capability_name: str,
    artifacts: Sequence[RuntimeArtifactFile],
) -> str:
    """Derive one provider/capability implementation identity from verified files."""

    normalized_plugin_id = validate_runtime_artifact_plugin_id(plugin_id)
    normalized_provider_id = _validate_runtime_artifact_identifier(
        "provider_id",
        provider_id,
    )
    normalized_capability_name = _validate_runtime_artifact_identifier(
        "capability_name",
        capability_name,
    )
    normalized_artifacts = normalize_runtime_artifact_files(artifacts)
    if not normalized_artifacts:
        raise RuntimeArtifactValidationError(
            "at least one artifact is required to derive a provider runtime artifact digest."
        )
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": PROVIDER_RUNTIME_ARTIFACT_DIGEST_PROTOCOL,
        "plugin_id": normalized_plugin_id,
        "provider_id": normalized_provider_id,
        "capability_name": normalized_capability_name,
        "artifacts": [artifact.canonical_value() for artifact in normalized_artifacts],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def validate_runtime_artifact_plugin_id(value: Any) -> str:
    return _validate_runtime_artifact_identifier("plugin_id", value)


def _validate_runtime_artifact_identifier(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise RuntimeArtifactValidationError(f"{field_name} must be a string.")
    identifier = value if type(value) is str else str.__str__(value)
    if type(identifier) is not str or not identifier:
        raise RuntimeArtifactValidationError(f"{field_name} must not be empty.")
    for character in str.__iter__(identifier):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise RuntimeArtifactValidationError(
                f"{field_name} must contain only Unicode scalar values."
            )
    if _PLUGIN_ID_PATTERN.fullmatch(identifier) is None:
        raise RuntimeArtifactValidationError(f"{field_name} must be a lowercase dotted identifier.")
    return identifier


def validate_runtime_artifact_digest(
    value: Any, *, field_name: str = "runtime artifact revision"
) -> str:
    if not isinstance(value, str):
        raise RuntimeArtifactValidationError(f"{field_name} must be a lowercase SHA-256 digest.")
    digest = value if type(value) is str else str.__str__(value)
    if type(digest) is not str or _SHA256_DIGEST_PATTERN.fullmatch(digest) is None:
        raise RuntimeArtifactValidationError(f"{field_name} must be a lowercase SHA-256 digest.")
    return digest


def _validate_path_component(characters: list[str]) -> None:
    if not characters:
        raise RuntimeArtifactValidationError(
            "runtime artifact paths must not contain empty segments."
        )
    if characters == ["."] or characters == [".", "."]:
        raise RuntimeArtifactValidationError(
            "runtime artifact paths must not contain dot segments."
        )


def _is_supported_sequence(value: Any) -> bool:
    return type(value) in {list, tuple, FrozenJsonArray}


def _unicode_scalar_utf8_width(code_point: int) -> int:
    if code_point <= 0x7F:
        return 1
    if code_point <= 0x7FF:
        return 2
    if code_point <= 0xFFFF:
        return 3
    return 4
