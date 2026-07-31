from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

MEMORY_REVECTORIZE_BINDING_SCHEMA_ID = "memory.revectorize.binding.v1"
MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_ID = "memory.revectorize.authority_scope.v1"
MEMORY_REVECTORIZE_JOB_TYPE = "memory.revectorize.v1"
MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_ID = "memory.revectorize.job_metadata.v1"
MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_ID = "memory.revectorize.job_authorization.v1"

MEMORY_REVECTORIZE_BINDING_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_JOB_METADATA_SCHEMA_VERSION = 1
MEMORY_REVECTORIZE_JOB_AUTHORIZATION_SCHEMA_VERSION = 1

_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider",
        "contract",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "provider_database_facet_id",
    )
)
_MEMORY_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
    )
)
_CONTRACT_FIELDS = frozenset(("steward_plugin_id", "contract_id", "contract_digest"))
_MEMORY_SCOPE_FIELDS = frozenset(("memory_scope_id", "digest"))
_SOURCE_FIELDS = frozenset(
    (
        "embedding_provider_id",
        "embedding_model_id",
        "vector_space_schema_id",
        "vector_space_digest",
    )
)
_BOUND_TARGET_FIELDS = frozenset(("binding", "authority_scope", "connection"))

_MODEL_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "caller",
        "provider",
        "contract",
        "model",
        "vector_space",
    )
)
_MODEL_BINDING_CALLER_FIELDS = frozenset(("plugin_id", "activated_manifest_digest"))
_MODEL_BINDING_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_MODEL_FIELDS = frozenset(("model_id",))
_VECTOR_SPACE_FIELDS = frozenset(("schema_id", "digest"))

_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "provider",
        "contract",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "provider_database_facet_id",
        "binding_digest",
    )
)
_TARGET_SUMMARY_FIELDS = frozenset(
    (
        "provider",
        "model",
        "vector_space",
        "data_egress",
        "connection",
        "binding",
        "authority_scope",
    )
)
_TARGET_PROVIDER_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "provider_class",
    )
)
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id", "connection_type_digest"))
_REFERENCE_FIELDS = frozenset(("schema_id", "digest"))

_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "job_type",
        "command_origin",
        "provider",
        "memory_scope",
        "source",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
        "idempotency_request_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
_JOB_AUTHORIZATION_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "job_id",
        "job_type",
        "job_metadata_digest",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    )
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255
_MAX_MODEL_ID_UTF8_BYTES = 255
_MAX_SETTINGS_REVISION_UTF8_BYTES = 255
_COMMAND_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))


class MemoryRevectorizationValidationError(ValueError):
    """Raised when closed Memory revectorization authority data is invalid."""


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise MemoryRevectorizationValidationError(
            "Memory revectorization data is not canonical JSON."
        ) from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryRevectorizationValidationError(f"{field_name} must be a JSON object.")
    try:
        _require_builtin_json_types(value, active_container_ids=set())
        compatible = to_json_compatible(value)
    except MemoryRevectorizationValidationError:
        raise
    except JsonValueValidationError as exc:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryRevectorizationValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_builtin_json_types(value: Any, *, active_container_ids: set[int]) -> None:
    if value is None or type(value) in {bool, int, float, str}:
        return
    if isinstance(value, Mapping):
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for key, nested_value in value.items():
                if type(key) is not str:
                    raise MemoryRevectorizationValidationError(
                        "Memory revectorization object keys must be built-in strings."
                    )
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except MemoryRevectorizationValidationError:
            raise
        except Exception as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    if type(value) is list:
        container_id = id(value)
        if container_id in active_container_ids:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for nested_value in value:
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        finally:
            active_container_ids.remove(container_id)
        return
    raise MemoryRevectorizationValidationError(
        "Memory revectorization values must use exact built-in JSON types."
    )


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} schema_version is unsupported.")


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise MemoryRevectorizationValidationError(f"{field_name} is unsupported.")


def _require_identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
    ):
        raise MemoryRevectorizationValidationError(f"{field_name} is invalid.")
    return value


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise MemoryRevectorizationValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if not value or value != value.strip():
        raise MemoryRevectorizationValidationError(f"{field_name} must not be empty or padded.")
    if len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise MemoryRevectorizationValidationError(f"{field_name} is too long.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value:
        raise MemoryRevectorizationValidationError(f"{field_name} must be a canonical UUID.")
    return value


def _require_false(field_name: str, value: Any) -> None:
    if type(value) is not bool or value is not False:
        raise MemoryRevectorizationValidationError(f"{field_name} must be false.")
