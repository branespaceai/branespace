from __future__ import annotations

import hashlib
import re
from collections.abc import (
    Mapping,
    Sequence,
)
from pathlib import (
    PurePosixPath,
    PureWindowsPath,
)
from types import MappingProxyType
from typing import Any
from uuid import (
    RFC_4122,
    UUID,
)

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID = "computer.resource.declaration.trusted_host.v1"
COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID = "computer.resource.descriptor.trusted_host.v1"
COMPUTER_RESOURCE_INSPECTION_RECORD_SCHEMA_ID = "computer.resource.inspect_record.v1"
COMPUTER_EXECUTION_DIRECT_PROFILE_ID = "computer.execute.direct_supervised.v1"
COMPUTER_EXECUTION_BINDING_SCHEMA_ID = "computer.execute.binding.trusted_host.v1"
COMPUTER_EXECUTION_LIMITS_SCHEMA_ID = "computer.execute.limits.direct_supervised.v1"
COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID = "computer.execute.policy.direct_supervised.v1"

COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL = "computer.resource.descriptor_digest.v1"
COMPUTER_RESOURCE_PRINCIPAL_DIGEST_PROTOCOL = "computer.resource.principal_digest.v1"
COMPUTER_RESOURCE_PHYSICAL_LOCK_DIGEST_PROTOCOL = "computer.resource.physical_lock_digest.v1"
COMPUTER_EXECUTION_LIMITS_DIGEST_PROTOCOL = "computer.execute.limits_digest.v1"
COMPUTER_EXECUTION_POLICY_DIGEST_PROTOCOL = "computer.execute.policy_digest.v1"
COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL = "computer.execute.binding_digest.v1"

COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST = "local_current_host"
COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER = "current_user"
COMPUTER_RESOURCE_TRUSTED_HOST = "trusted_host"
COMPUTER_RESOURCE_CONTAINMENT_NONE = "none"
COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV = "posix_argv"
COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT = "windows_create_process_msvcrt"
COMPUTER_RESOURCE_PLATFORM_MACOS = "macos"
COMPUTER_RESOURCE_PLATFORM_LINUX = "linux"
COMPUTER_RESOURCE_PLATFORM_WINDOWS = "windows"

COMPUTER_EXECUTION_DIRECT_ACTOR_ID = "local.node.operator"
COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS = ("local.cli", "local.http")
COMPUTER_EXECUTION_DIRECT_RISK_CLASS = "critical"
COMPUTER_EXECUTION_DIRECT_PRESENTER_ID = "computer.execute.presenter.local_cli_controlling_tty.v1"
COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD = (
    "computer.execute.approval.controlling_tty_exact_phrase.v1"
)

COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED = "resource_quarantined"
COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING = "handler_missing"
COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR = "supervisor_unavailable"

COMPUTER_RESOURCE_MAX_DESCRIPTOR_CANONICAL_BYTES = 32_768
COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS = 256
COMPUTER_RESOURCE_MAX_SHELL_PROFILES = 16
COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES = 255
COMPUTER_RESOURCE_MAX_OPAQUE_REVISION_BYTES = 255
COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES = 256
COMPUTER_RESOURCE_MAX_PLATFORM_FIELD_BYTES = 128
COMPUTER_RESOURCE_MAX_EXECUTABLE_BYTES = 4_096

COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS = 120_000
COMPUTER_EXECUTION_MAX_STREAM_BYTES = 786_432
COMPUTER_EXECUTION_MAX_ARGUMENT_COUNT = 128
COMPUTER_EXECUTION_MAX_ARGUMENT_BYTES = 8_192
COMPUTER_EXECUTION_MAX_AGGREGATE_ARGUMENT_BYTES = 65_536
COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT = 32_767
COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS = 300

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_PLATFORM_FAMILIES = frozenset(
    (
        COMPUTER_RESOURCE_PLATFORM_MACOS,
        COMPUTER_RESOURCE_PLATFORM_LINUX,
        COMPUTER_RESOURCE_PLATFORM_WINDOWS,
    )
)
_POSIX_PLATFORM_FAMILIES = frozenset(
    (COMPUTER_RESOURCE_PLATFORM_MACOS, COMPUTER_RESOURCE_PLATFORM_LINUX)
)
_UNAVAILABLE_CODES = frozenset(
    (
        COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
        COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
        COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    )
)

_DECLARATION_FIELDS = frozenset(
    (
        "schema_id",
        "provider_resource_id",
        "provider_principal_revision",
        "display_label",
        "target_kind",
        "platform_family",
        "platform_release",
        "platform_build",
        "architecture",
        "shell_profiles",
        "principal_class",
        "trust_class",
        "containment",
        "affordances",
        "limits",
    )
)
_SHELL_PROFILE_FIELDS = frozenset(
    ("shell_profile_id", "executable", "executable_revision", "dialect_id")
)
_AFFORDANCE_FIELDS = frozenset(
    (
        "filesystem",
        "network",
        "persistence",
        "stdin",
        "pty",
        "streaming",
        "background",
        "descendant_lifetime",
    )
)
_LIMIT_FIELDS = frozenset(
    (
        "schema_id",
        "deadline_milliseconds",
        "stdout_bytes",
        "stderr_bytes",
        "argument_count",
        "argument_bytes",
        "aggregate_argument_bytes",
        "command_line_limit",
        "command_line_unit",
        "concurrency",
    )
)
_DESCRIPTOR_FIELDS = frozenset(
    (
        "schema_id",
        "resource_reference",
        "descriptor_revision",
        "descriptor_digest",
        "display_label",
        "target_kind",
        "platform_family",
        "platform_release",
        "platform_build",
        "architecture",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "argument_transport_id",
        "shell_profiles",
        "principal_class",
        "trust_class",
        "containment",
        "affordances",
        "limits",
    )
)
_INSPECTION_FIELDS = frozenset(("schema_id", "descriptor", "execution_ready", "unavailable_code"))
_POLICY_FIELDS = frozenset(
    (
        "schema_id",
        "profile_id",
        "actor_id",
        "allowed_origins",
        "risk_class",
        "trust_class",
        "containment",
        "presenter_id",
        "approval_method",
        "challenge_lifetime_seconds",
        "limits_digest",
    )
)
_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "profile_id",
        "capability_name",
        "host_generation_id",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "resource_reference",
        "provider_resource_id",
        "resource_descriptor_revision",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "platform_family",
        "principal_class",
        "principal_digest",
        "trust_class",
        "containment",
        "policy_digest",
        "limits_digest",
        "binding_digest",
    )
)


class ComputerResourceBindingValidationError(ValueError):
    """Raised when a direct-supervised resource value fails its closed contract."""


def _sha256_envelope(protocol: str, field_name: str, value: Any) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": protocol,
        field_name: value,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _platform_contract(platform_family: str) -> tuple[str, str, str]:
    if platform_family in _POSIX_PLATFORM_FAMILIES:
        return (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        )
    if platform_family == COMPUTER_RESOURCE_PLATFORM_WINDOWS:
        return (
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
        )
    raise ComputerResourceBindingValidationError("platform_family is unsupported.")


def _closed_object(
    value: Any,
    expected_fields: frozenset[str],
    field_name: str,
) -> Mapping[str, Any]:
    if type(value) not in {dict, MappingProxyType}:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an exact JSON object.")
    if any(type(key) is not str for key in value):
        raise ComputerResourceBindingValidationError(f"{field_name} keys must be exact strings.")
    if set(value) != expected_fields:
        raise ComputerResourceBindingValidationError(f"{field_name} fields are invalid.")
    return value


def _require_array(value: Any, field_name: str) -> Sequence[Any]:
    if type(value) not in {list, tuple, FrozenJsonArray}:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an array.")
    return value


def _require_array_maximum(
    value: Sequence[Any],
    field_name: str,
    *,
    maximum: int,
) -> None:
    if len(value) > maximum:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must contain at most {maximum} items."
        )


def _require_literal(field_name: str, value: Any, literal: str) -> str:
    if type(value) is not str or value != literal:
        raise ComputerResourceBindingValidationError(f"{field_name} is unsupported.")
    return value


def _require_identifier(field_name: str, value: Any) -> str:
    identifier = _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES,
        empty=False,
    )
    if _IDENTIFIER_PATTERN.fullmatch(identifier) is None:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a bounded lowercase dotted identifier."
        )
    return identifier


def _require_platform_family(value: Any) -> str:
    if type(value) is not str or value not in _PLATFORM_FAMILIES:
        raise ComputerResourceBindingValidationError("platform_family is unsupported.")
    return value


def _require_platform_field(field_name: str, value: Any, *, empty: bool) -> str:
    return _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_PLATFORM_FIELD_BYTES,
        empty=empty,
    )


def _require_executable_text(value: Any) -> str:
    executable = _require_bounded_text(
        "executable",
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_EXECUTABLE_BYTES,
        empty=False,
    )
    if "\x00" in executable:
        raise ComputerResourceBindingValidationError("executable must not contain NUL.")
    return executable


def _require_absolute_executable(value: str, *, platform_family: str) -> None:
    path = (
        PurePosixPath(value)
        if platform_family in _POSIX_PLATFORM_FAMILIES
        else PureWindowsPath(value)
    )
    if not path.is_absolute():
        raise ComputerResourceBindingValidationError(
            "shell profile executable must be absolute for platform_family."
        )


def _require_opaque_revision(field_name: str, value: Any) -> str:
    revision = _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_OPAQUE_REVISION_BYTES,
        empty=False,
    )
    if "\x00" in revision or revision[0].isspace() or revision[-1].isspace():
        raise ComputerResourceBindingValidationError(
            f"{field_name} must not contain NUL or leading/trailing Unicode whitespace."
        )
    return revision


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
    empty: bool,
) -> str:
    if type(value) is not str:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an exact string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ComputerResourceBindingValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if not empty and not value:
        raise ComputerResourceBindingValidationError(f"{field_name} must not be empty.")
    if len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise ComputerResourceBindingValidationError(f"{field_name} exceeds its UTF-8 byte limit.")
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise ComputerResourceBindingValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerResourceBindingValidationError(f"{field_name} must be a canonical UUID.")
    return value


def _require_integer_range(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be an integer from {minimum} through {maximum}."
        )
    return value


def _require_bool(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise ComputerResourceBindingValidationError(f"{field_name} must be boolean.")
    return value
