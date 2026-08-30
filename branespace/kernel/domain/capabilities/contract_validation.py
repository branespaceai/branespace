from __future__ import annotations

from collections.abc import (
    Iterator,
    Mapping,
    Sequence,
)
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    _is_integer,
    _require_unicode_scalar_string,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    DIGEST_PATTERN,
    IDENTIFIER_PATTERN,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    MAX_VERSION_COMPONENT,
    VERSIONED_IDENTIFIER_PATTERN,
    CapabilityContractDeclarationValidationError,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_AGENT_RUN_PROVIDER_RESULT_RESPONSE_ROLE_IDENTITIES = frozenset(
    {
        ("agent.run", "agent.run.provider_result.v1"),
        ("agent.run", "agent.run.artifact_provider_result.v1"),
    }
)


def _require_mapping(field_name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be an object.")
    return value


def _snapshot_bounded_mapping(
    field_name: str,
    value: Any,
    *,
    allowed: frozenset[str],
) -> dict[str, Any]:
    mapping = _require_mapping(field_name, value)
    snapshot: dict[str, Any] = {}
    for index, (key, nested_value) in enumerate(mapping.items(), start=1):
        if not isinstance(key, str):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        key = key if type(key) is str else str.__str__(key)
        if index > len(allowed) or key not in allowed:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        if key in snapshot:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains duplicate fields."
            )
        snapshot[key] = nested_value
    return snapshot


def _require_sequence(field_name: str, value: Any) -> Sequence[Any]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a list.")
    return value


def _snapshot_bounded_sequence(
    field_name: str,
    value: Any,
    *,
    maximum_items: int,
    limit_message: str,
) -> tuple[Any, ...]:
    sequence = _require_sequence(field_name, value)
    items: list[Any] = []
    for item in _iter_sequence(sequence):
        if len(items) >= maximum_items:
            raise CapabilityContractDeclarationValidationError(limit_message)
        items.append(item)
    return tuple(items)


def _require_string_sequence(
    field_name: str,
    value: Any,
    *,
    allow_empty_items: bool,
    maximum_items: int,
    maximum_item_utf8_bytes: int | None = None,
) -> tuple[str, ...]:
    sequence = _snapshot_bounded_sequence(
        field_name,
        value,
        maximum_items=maximum_items,
        limit_message=f"{field_name} exceeds the member limit.",
    )
    return tuple(
        _require_unicode_scalar_string(
            f"{field_name} item",
            item,
            allow_empty=allow_empty_items,
            maximum_utf8_bytes=maximum_item_utf8_bytes,
        )
        for item in sequence
    )


def _require_exact_fields(
    field_name: str,
    value: Mapping[str, Any],
    expected: frozenset[str],
) -> None:
    keys = _bounded_mapping_keys(field_name, value, allowed=expected)
    missing = expected - keys
    if missing:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} is missing fields: {_format_names(missing)}."
        )


def _bounded_mapping_keys(
    field_name: str,
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
) -> set[str]:
    keys: set[str] = set()
    for index, key in enumerate(value, start=1):
        if not isinstance(key, str):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        key = key if type(key) is str else str.__str__(key)
        if index > len(allowed) or key not in allowed:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains unknown fields."
            )
        if key in keys:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} contains duplicate fields."
            )
        keys.add(key)
    return keys


def _require_required_and_allowed_fields(
    field_name: str,
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    allowed: frozenset[str],
) -> None:
    keys = _bounded_mapping_keys(field_name, value, allowed=allowed)
    missing = required - keys
    if missing:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} is missing fields: {_format_names(missing)}."
        )


def _validate_identifier(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a string.")
    if str.__len__(value) == 0:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} exceeds the identifier byte limit or is empty."
        )
    try:
        identifier = _require_unicode_scalar_string(
            field_name,
            value,
            allow_empty=False,
            maximum_utf8_bytes=MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
        )
    except CapabilityContractDeclarationValidationError as exc:
        if "exceeds the byte limit" in str(exc):
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} exceeds the identifier byte limit or is empty."
            ) from exc
        raise
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    return identifier


def _validate_versioned_identifier(field_name: str, value: Any) -> str:
    identifier = _validate_identifier(field_name, value)
    match = VERSIONED_IDENTIFIER_PATTERN.fullmatch(identifier)
    if match is None or int(match.group("version")) > MAX_VERSION_COMPONENT:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must end in a supported positive .vN version."
        )
    return identifier


def _require_identifier_prefix(field_name: str, value: str, prefix: str) -> None:
    if not value.startswith(prefix):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} does not match its capability prefix."
        )


def _require_contract_schema_id(
    field_name: str,
    value: str,
    *,
    capability_name: str,
    schema_role: CapabilityContractSchemaRole,
) -> None:
    if (
        schema_role is CapabilityContractSchemaRole.RESPONSE
        and (capability_name, value) in _AGENT_RUN_PROVIDER_RESULT_RESPONSE_ROLE_IDENTITIES
    ):
        return
    _require_identifier_prefix(field_name, value, f"{capability_name}.{schema_role.value}.")


def _validate_digest(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    digest = _require_unicode_scalar_string(
        field_name,
        value,
        allow_empty=False,
        maximum_utf8_bytes=71,
    )
    if len(digest) != 71 or DIGEST_PATTERN.fullmatch(digest) is None:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    return digest


def _require_exact_string(field_name: str, value: Any, expected: str) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} is not supported.")
    snapshot = _require_unicode_scalar_string(
        field_name,
        value,
        allow_empty=False,
        maximum_utf8_bytes=len(expected.encode("utf-8")),
    )
    if snapshot != expected:
        raise CapabilityContractDeclarationValidationError(f"{field_name} is not supported.")
    return snapshot


def _optional_bounded_integer(
    value: Mapping[str, Any],
    key: str,
    *,
    field_name: str,
    minimum: int,
    maximum: int,
) -> int | None:
    if key not in value:
        return None
    return _require_bounded_integer(
        f"{field_name}.{key}", value[key], minimum=minimum, maximum=maximum
    )


def _require_bounded_integer(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if not _is_integer(value) or value < minimum or value > maximum:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must be an integer from {minimum} through {maximum}."
        )
    return value


def _require_ordered_bounds(
    field_name: str,
    minimum: int | None,
    maximum: int | None,
) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} minimum must not exceed maximum."
        )


def _reject_duplicate_values(field_name: str, values: Sequence[str]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    if duplicates:
        raise CapabilityContractDeclarationValidationError(
            f"{field_name} must not contain duplicates."
        )


def _validate_schema_role(
    value: CapabilityContractSchemaRole | str,
) -> CapabilityContractSchemaRole:
    if isinstance(value, CapabilityContractSchemaRole):
        return value
    if isinstance(value, str):
        value = value if type(value) is str else str.__str__(value)
        try:
            return CapabilityContractSchemaRole(value)
        except ValueError as exc:
            raise CapabilityContractDeclarationValidationError(
                "schema_role is not supported."
            ) from exc
    raise CapabilityContractDeclarationValidationError("schema_role must be a string.")


def _iter_sequence(value: Sequence[Any]) -> Iterator[Any]:
    if isinstance(value, list):
        return list.__iter__(value)
    if isinstance(value, FrozenJsonArray):
        return FrozenJsonArray.__iter__(value)
    return iter(value)


def _format_names(values: set[str] | frozenset[str]) -> str:
    return ", ".join(sorted(values))
