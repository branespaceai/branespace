"""Pure validation for the exact safe computer resource used by the live gate."""

from __future__ import annotations

import json

from tools.four_role_acceptance_support.base import (
    FourRoleAcceptanceError,
    require_prefixed_sha256,
    required_mapping,
    required_uuid,
)

_HTTP_OPTION_FIELDS = frozenset(("computer_selection_id", "resource_reference", "descriptor"))
_SAFE_DESCRIPTOR_VALUES = {
    "target_kind": "local_current_host",
    "platform_family": "macos",
    "contract_steward_plugin_id": "ai.branespace.core.computer_resources",
    "contract_id": "computer.execute.trusted_host.posix_argv.v1",
    "contract_digest": ("sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c"),
    "argument_transport_id": "posix_argv",
    "principal_class": "current_user",
    "trust_class": "trusted_host",
    "containment": "none",
}
_CLI_RESOURCE_HEADER = b"Available computer resources:"
_CLI_RESOURCE_PROMPT = b"Type exactly: select <resource_reference>"
_CLI_GOAL_EOF_ECHO_PREFIX = b"^D\b\b"


def has_complete_cli_resource_frame(transcript: bytes | bytearray) -> bool:
    """Return whether an exact production resource-selection frame is complete."""

    lines = _complete_cli_lines(transcript)
    return any(
        index + 2 < len(lines)
        and lines[index] == _CLI_RESOURCE_HEADER
        and lines[index + 2] == _CLI_RESOURCE_PROMPT
        for index in range(len(lines))
    )


def safe_resource_reference_from_cli_transcript(
    transcript: bytes | bytearray,
) -> str:
    """Return the sole ready exact resource from a production CLI projection."""

    lines = _complete_cli_lines(transcript)
    headers = tuple(index for index, line in enumerate(lines) if line == _CLI_RESOURCE_HEADER)
    prompts = tuple(index for index, line in enumerate(lines) if line == _CLI_RESOURCE_PROMPT)
    if len(headers) != 1 or len(prompts) != 1 or prompts[0] != headers[0] + 2:
        raise FourRoleAcceptanceError(
            "The exact current-user computer resource was not selectable."
        )
    try:
        projection = json.loads(
            lines[headers[0] + 1].decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise FourRoleAcceptanceError(
            "The exact current-user computer resource was not selectable."
        ) from exc
    if type(projection) is not list or len(projection) != 1:
        raise FourRoleAcceptanceError(
            "The exact current-user computer resource was not selectable."
        )
    try:
        record = _parse_computer_resource_inspection_record(projection[0])
    except (ImportError, TypeError, ValueError) as exc:
        raise FourRoleAcceptanceError(
            "The exact current-user computer resource was not selectable."
        ) from exc
    if record.execution_ready is not True or record.unavailable_code is not None:
        raise FourRoleAcceptanceError(
            "The exact current-user computer resource was not selectable."
        )
    return _safe_descriptor_resource_reference(record.descriptor.payload)


def safe_resource_reference_from_http_options(options: object) -> str:
    """Return the sole exact resource from a production HTTP composition projection."""

    if type(options) is not list or len(options) != 1:
        raise FourRoleAcceptanceError("HTTP composition did not expose one exact macOS resource.")
    option = required_mapping(options[0], "HTTP computer composition option")
    if frozenset(option) != _HTTP_OPTION_FIELDS:
        raise FourRoleAcceptanceError("HTTP composition did not expose one exact macOS resource.")
    require_prefixed_sha256(
        option.get("computer_selection_id"),
        label="computer selection",
    )
    reference = required_uuid(option.get("resource_reference"), label="resource")
    descriptor_reference = _safe_descriptor_resource_reference(option.get("descriptor"))
    if descriptor_reference != reference:
        raise FourRoleAcceptanceError("HTTP composition did not expose one exact macOS resource.")
    return reference


def _safe_descriptor_resource_reference(value: object) -> str:
    try:
        descriptor = _parse_computer_resource_descriptor(value)
    except (ImportError, TypeError, ValueError) as exc:
        raise FourRoleAcceptanceError("Safe computer resource descriptor is invalid.") from exc
    if any(
        getattr(descriptor, field) != expected
        for field, expected in _SAFE_DESCRIPTOR_VALUES.items()
    ):
        raise FourRoleAcceptanceError("Safe computer resource descriptor is invalid.")
    return required_uuid(descriptor.resource_reference, label="resource")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _complete_cli_lines(transcript: bytes | bytearray) -> tuple[bytes, ...]:
    parts = bytes(transcript).split(b"\n")
    lines = tuple(part[:-1] if part.endswith(b"\r") else part for part in parts[:-1])
    return tuple(
        _CLI_RESOURCE_HEADER if line == _CLI_GOAL_EOF_ECHO_PREFIX + _CLI_RESOURCE_HEADER else line
        for line in lines
    )


def _parse_computer_resource_descriptor(value: object) -> object:
    from branespace.kernel.domain.computer.resources.resource_descriptors import (
        parse_computer_resource_descriptor,
    )

    return parse_computer_resource_descriptor(value)


def _parse_computer_resource_inspection_record(value: object) -> object:
    from branespace.kernel.domain.computer.resources.resource_descriptors import (
        parse_computer_resource_inspection_record,
    )

    return parse_computer_resource_inspection_record(value)


__all__ = (
    "has_complete_cli_resource_frame",
    "safe_resource_reference_from_cli_transcript",
    "safe_resource_reference_from_http_options",
)
