from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

COMPUTER_EXECUTE_CAPABILITY_NAME = "computer.execute"
COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"

COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID = "computer.execute.trusted_host.posix_argv.v1"
COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST = (
    "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c"
)
COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_SEMANTIC_PROFILE_ID = (
    "computer.execute.semantics.trusted_host.posix_argv.v1"
)
COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_PACKAGE_IDENTITY = (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)

COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID = (
    "computer.execute.trusted_host.windows_create_process.v1"
)
COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST = (
    "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b"
)
COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_SEMANTIC_PROFILE_ID = (
    "computer.execute.semantics.trusted_host.windows_create_process.v1"
)
COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_PACKAGE_IDENTITY = (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)

COMPUTER_EXECUTE_REQUEST_SCHEMA_ID = "computer.execute.request.trusted_host.v1"
COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID = "computer.execute.response.trusted_host.v1"
COMPUTER_EXECUTE_WINDOWS_COMMAND_LINE_PROTOCOL_ID = (
    "computer.execute.windows_command_line.msvcrt.v1"
)
COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION = 1
COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION = 1

# A provider declaration and descriptor must match this invariant. It grants no
# authority; ADR-122 requires separate exact supervised or finite delegated
# authority for every operation.
COMPUTER_EXECUTE_REQUIRED_RISK_CLASS = RiskClass.CRITICAL

COMPUTER_EXECUTE_MAX_PATH_SCALARS = 4_096
COMPUTER_EXECUTE_MAX_PATH_UTF8_BYTES = 4_096
COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT = 128
COMPUTER_EXECUTE_MAX_ARGUMENT_SCALARS = 8_192
COMPUTER_EXECUTE_MAX_ARGUMENT_UTF8_BYTES = 8_192
COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_SCALARS = 65_536
COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_UTF8_BYTES = 65_536
COMPUTER_EXECUTE_MAX_STREAM_BYTES = 786_432
COMPUTER_EXECUTE_MAX_STREAM_BASE64_CHARACTERS = 1_048_576
COMPUTER_EXECUTE_MAX_TERMINATION_CODE = 4_294_967_295
COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE = 255
COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE = 127
COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS = 32_767

COMPUTER_EXECUTION_OUTCOME_COMPLETED = "completed"
COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED = "launch_failed"
COMPUTER_EXECUTION_OUTCOME_CANCELLED = "cancelled"
COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED = "deadline_exceeded"
COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED = "output_limit_exceeded"
COMPUTER_EXECUTION_PROVIDER_OUTCOMES = frozenset(
    (
        COMPUTER_EXECUTION_OUTCOME_COMPLETED,
        COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED,
        COMPUTER_EXECUTION_OUTCOME_CANCELLED,
        COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
        COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED,
    )
)

_SUPPORTED_CONTRACT_IDS = frozenset(
    (
        COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    )
)
_REQUEST_FIELDS = frozenset(("schema_version", "executable", "arguments", "cwd"))
_RESPONSE_FIELDS = frozenset(("schema_version", "outcome", "termination", "stdout", "stderr"))
_RESPONSE_REQUIRED_FIELDS = frozenset(("schema_version", "outcome"))
_TERMINATION_FIELDS = frozenset(("kind", "code"))
_TERMINATION_KINDS = frozenset(("exit_code", "signal"))
_STREAM_FIELDS = frozenset(("data_base64", "byte_count", "complete"))


class ComputerExecutionContractValidationError(ValueError):
    """Raised when computer.execute payload data violates its exact contract."""


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionRequest:
    """An immutable provider request paired with its host-bound contract identity.

    ``contract_id`` is host context and is deliberately not part of ``payload``.
    The provider-visible payload remains the four-field ADR-122 request.
    """

    payload: Mapping[str, Any]
    contract_id: str

    def __post_init__(self) -> None:
        contract_id = _require_supported_contract_id(self.contract_id)
        object.__setattr__(self, "contract_id", contract_id)
        object.__setattr__(
            self,
            "payload",
            validate_computer_execution_request_payload(
                self.payload,
                contract_id=contract_id,
            ),
        )

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        *,
        contract_id: str,
    ) -> ComputerExecutionRequest:
        return cls(payload=payload, contract_id=contract_id)

    @property
    def executable(self) -> str:
        return self.payload["executable"]

    @property
    def arguments(self) -> tuple[str, ...]:
        return tuple(self.payload["arguments"])

    @property
    def cwd(self) -> str:
        return self.payload["cwd"]


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionResponse:
    """An immutable, bounded provider observation for one exact contract."""

    payload: Mapping[str, Any]
    contract_id: str

    def __post_init__(self) -> None:
        contract_id = _require_supported_contract_id(self.contract_id)
        object.__setattr__(self, "contract_id", contract_id)
        object.__setattr__(
            self,
            "payload",
            validate_computer_execution_response_payload(
                self.payload,
                contract_id=contract_id,
            ),
        )

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        *,
        contract_id: str,
    ) -> ComputerExecutionResponse:
        return cls(payload=payload, contract_id=contract_id)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]

    @property
    def stdout_bytes(self) -> bytes | None:
        return _response_stream_bytes(self.payload, "stdout")

    @property
    def stderr_bytes(self) -> bytes | None:
        return _response_stream_bytes(self.payload, "stderr")


def validate_computer_execution_request_payload(
    payload: Any,
    *,
    contract_id: str,
) -> Mapping[str, Any]:
    """Validate and freeze one closed provider request for an exact package."""

    contract_id = _require_supported_contract_id(contract_id)
    contract_payload = _json_object(payload, "computer execution request")
    _require_exact_fields(
        contract_payload,
        _REQUEST_FIELDS,
        "computer execution request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
        "computer execution request",
    )

    path_validator = (
        _require_absolute_posix_path
        if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        else _require_absolute_windows_path
    )
    path_validator(contract_payload["executable"], "computer execution executable")
    path_validator(contract_payload["cwd"], "computer execution cwd")
    _validate_arguments(contract_payload["arguments"])
    return freeze_json_like(contract_payload)


def validate_posix_computer_execution_request_payload(payload: Any) -> Mapping[str, Any]:
    return validate_computer_execution_request_payload(
        payload,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def validate_windows_computer_execution_request_payload(payload: Any) -> Mapping[str, Any]:
    return validate_computer_execution_request_payload(
        payload,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    )


def validate_computer_execution_response_payload(
    payload: Any,
    *,
    contract_id: str,
) -> Mapping[str, Any]:
    """Validate and freeze one bounded provider response for an exact package."""

    contract_id = _require_supported_contract_id(contract_id)
    contract_payload = _json_object(payload, "computer execution response")
    _require_allowed_and_required_fields(
        contract_payload,
        allowed=_RESPONSE_FIELDS,
        required=_RESPONSE_REQUIRED_FIELDS,
        field_name="computer execution response",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
        "computer execution response",
    )

    outcome = contract_payload["outcome"]
    if not isinstance(outcome, str) or outcome not in COMPUTER_EXECUTION_PROVIDER_OUTCOMES:
        raise ComputerExecutionContractValidationError(
            "computer execution response outcome is unsupported."
        )

    if "termination" in contract_payload:
        _validate_termination(
            contract_payload["termination"],
            contract_id=contract_id,
        )

    stdout_present = "stdout" in contract_payload
    stderr_present = "stderr" in contract_payload
    if stdout_present != stderr_present:
        raise ComputerExecutionContractValidationError(
            "computer execution response stream observations must appear together."
        )
    if stdout_present:
        _validate_stream(contract_payload["stdout"], "computer execution response stdout")
        _validate_stream(contract_payload["stderr"], "computer execution response stderr")

    _validate_response_shape(
        contract_payload,
        outcome=outcome,
        streams_present=stdout_present,
    )
    return freeze_json_like(contract_payload)


def validate_posix_computer_execution_response_payload(payload: Any) -> Mapping[str, Any]:
    return validate_computer_execution_response_payload(
        payload,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def validate_windows_computer_execution_response_payload(payload: Any) -> Mapping[str, Any]:
    return validate_computer_execution_response_payload(
        payload,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    )


def render_windows_msvcrt_command_line(
    request: ComputerExecutionRequest,
    *,
    maximum_utf16_code_units: int,
) -> str:
    """Render the exact CreateProcessW command line fixed by the Windows package.

    The executable is also passed separately as ``lpApplicationName`` by a
    provider. This pure renderer includes it as the command line's first token,
    applies the MSVCRT-compatible backslash-and-quote algorithm, then enforces
    the sealed host-context limit including the terminating NUL. The bound is
    deliberately not a provider request field.
    """

    if type(request) is not ComputerExecutionRequest:
        raise ComputerExecutionContractValidationError(
            "Windows command-line rendering requires a ComputerExecutionRequest."
        )
    if request.contract_id != COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        raise ComputerExecutionContractValidationError(
            "Windows command-line rendering requires the Windows contract."
        )
    if (
        not _is_int(maximum_utf16_code_units)
        or not 1
        <= maximum_utf16_code_units
        <= COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS
    ):
        raise ComputerExecutionContractValidationError(
            "Windows command-line UTF-16 limit is outside the supported range."
        )

    command_line = " ".join(
        _render_windows_msvcrt_argument(value) for value in (request.executable, *request.arguments)
    )
    utf16_code_units = len(command_line.encode("utf-16-le")) // 2 + 1
    if utf16_code_units > maximum_utf16_code_units:
        raise ComputerExecutionContractValidationError(
            "Windows command line exceeds the sealed UTF-16 limit."
        )
    return command_line


def _render_windows_msvcrt_argument(value: str) -> str:
    quote = not value or " " in value or "\t" in value
    rendered: list[str] = ['"'] if quote else []
    backslash_count = 0

    for character in value:
        if character == "\\":
            backslash_count += 1
            continue
        if character == '"':
            rendered.append("\\" * ((backslash_count * 2) + 1))
            rendered.append('"')
            backslash_count = 0
            continue
        if backslash_count:
            rendered.append("\\" * backslash_count)
            backslash_count = 0
        rendered.append(character)

    if quote:
        rendered.append("\\" * (backslash_count * 2))
        rendered.append('"')
    elif backslash_count:
        rendered.append("\\" * backslash_count)
    return "".join(rendered)


def _validate_arguments(value: Any) -> None:
    if not isinstance(value, list):
        raise ComputerExecutionContractValidationError(
            "computer execution arguments must be an array."
        )
    if len(value) > COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT:
        raise ComputerExecutionContractValidationError(
            "computer execution argument cardinality exceeds the supported limit."
        )

    aggregate_scalars = 0
    aggregate_utf8_bytes = 0
    for argument in value:
        scalars, utf8_bytes = _validate_bounded_payload_string(
            argument,
            "computer execution argument",
            maximum_scalars=COMPUTER_EXECUTE_MAX_ARGUMENT_SCALARS,
            maximum_utf8_bytes=COMPUTER_EXECUTE_MAX_ARGUMENT_UTF8_BYTES,
            allow_empty=True,
        )
        aggregate_scalars += scalars
        aggregate_utf8_bytes += utf8_bytes
        if (
            aggregate_scalars > COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_SCALARS
            or aggregate_utf8_bytes > COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_UTF8_BYTES
        ):
            raise ComputerExecutionContractValidationError(
                "computer execution arguments exceed the aggregate limit."
            )


def _require_absolute_posix_path(value: Any, field_name: str) -> None:
    _validate_bounded_payload_string(
        value,
        field_name,
        maximum_scalars=COMPUTER_EXECUTE_MAX_PATH_SCALARS,
        maximum_utf8_bytes=COMPUTER_EXECUTE_MAX_PATH_UTF8_BYTES,
        allow_empty=False,
    )
    if not PurePosixPath(value).is_absolute():
        raise ComputerExecutionContractValidationError(
            f"{field_name} must be an absolute POSIX path."
        )


def _require_absolute_windows_path(value: Any, field_name: str) -> None:
    _validate_bounded_payload_string(
        value,
        field_name,
        maximum_scalars=COMPUTER_EXECUTE_MAX_PATH_SCALARS,
        maximum_utf8_bytes=COMPUTER_EXECUTE_MAX_PATH_UTF8_BYTES,
        allow_empty=False,
    )
    if not PureWindowsPath(value).is_absolute():
        raise ComputerExecutionContractValidationError(
            f"{field_name} must be an absolute Windows path."
        )


def _validate_bounded_payload_string(
    value: Any,
    field_name: str,
    *,
    maximum_scalars: int,
    maximum_utf8_bytes: int,
    allow_empty: bool,
) -> tuple[int, int]:
    if not isinstance(value, str):
        raise ComputerExecutionContractValidationError(f"{field_name} must be a string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in str.__iter__(value)):
        raise ComputerExecutionContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if "\0" in value:
        raise ComputerExecutionContractValidationError(f"{field_name} must not contain NUL.")
    scalar_count = len(value)
    if not allow_empty and scalar_count == 0:
        raise ComputerExecutionContractValidationError(f"{field_name} must not be empty.")
    utf8_byte_count = len(value.encode("utf-8"))
    if scalar_count > maximum_scalars or utf8_byte_count > maximum_utf8_bytes:
        raise ComputerExecutionContractValidationError(f"{field_name} exceeds the supported limit.")
    return scalar_count, utf8_byte_count


def _validate_termination(value: Any, *, contract_id: str) -> None:
    if not isinstance(value, Mapping):
        raise ComputerExecutionContractValidationError(
            "computer execution response termination must be an object."
        )
    _require_exact_fields(
        value,
        _TERMINATION_FIELDS,
        "computer execution response termination",
    )
    kind = value["kind"]
    if not isinstance(kind, str) or kind not in _TERMINATION_KINDS:
        raise ComputerExecutionContractValidationError(
            "computer execution response termination kind is unsupported."
        )
    if (
        contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
        and kind == "signal"
    ):
        raise ComputerExecutionContractValidationError(
            "Windows computer execution responses cannot report signal termination."
        )
    code = value["code"]
    if not _is_int(code) or not 0 <= code <= COMPUTER_EXECUTE_MAX_TERMINATION_CODE:
        raise ComputerExecutionContractValidationError(
            "computer execution response termination code is outside the supported range."
        )
    if kind == "signal" and code == 0:
        raise ComputerExecutionContractValidationError(
            "POSIX computer execution signal termination code must be positive."
        )
    if (
        contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        and kind == "exit_code"
        and code > COMPUTER_EXECUTE_MAX_POSIX_EXIT_CODE
    ):
        raise ComputerExecutionContractValidationError(
            "POSIX computer execution exit code is outside the supported range."
        )
    if (
        contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        and kind == "signal"
        and code > COMPUTER_EXECUTE_MAX_POSIX_SIGNAL_CODE
    ):
        raise ComputerExecutionContractValidationError(
            "POSIX computer execution signal code is outside the supported range."
        )


def _validate_stream(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ComputerExecutionContractValidationError(f"{field_name} must be an object.")
    _require_exact_fields(value, _STREAM_FIELDS, field_name)

    byte_count = value["byte_count"]
    if not _is_int(byte_count) or not 0 <= byte_count <= COMPUTER_EXECUTE_MAX_STREAM_BYTES:
        raise ComputerExecutionContractValidationError(
            f"{field_name} byte_count is outside the supported range."
        )
    if type(value["complete"]) is not bool:
        raise ComputerExecutionContractValidationError(f"{field_name} complete must be a boolean.")

    decoded = _decode_canonical_stream_base64(value["data_base64"], field_name)
    if len(decoded) != byte_count:
        raise ComputerExecutionContractValidationError(
            f"{field_name} byte_count does not match retained data."
        )


def _decode_canonical_stream_base64(value: Any, field_name: str) -> bytes:
    if not isinstance(value, str):
        raise ComputerExecutionContractValidationError(
            f"{field_name} data_base64 must be a string."
        )
    if len(value) > COMPUTER_EXECUTE_MAX_STREAM_BASE64_CHARACTERS:
        raise ComputerExecutionContractValidationError(
            f"{field_name} retained data exceeds the supported limit."
        )
    if any(0xD800 <= ord(character) <= 0xDFFF for character in str.__iter__(value)):
        raise ComputerExecutionContractValidationError(
            f"{field_name} data_base64 is not canonical base64."
        )
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ComputerExecutionContractValidationError(
            f"{field_name} data_base64 is not canonical base64."
        ) from exc
    if len(decoded) > COMPUTER_EXECUTE_MAX_STREAM_BYTES:
        raise ComputerExecutionContractValidationError(
            f"{field_name} retained data exceeds the supported limit."
        )
    if base64.b64encode(decoded).decode("ascii") != value:
        raise ComputerExecutionContractValidationError(
            f"{field_name} data_base64 is not canonical base64."
        )
    return decoded


def _validate_response_shape(
    payload: Mapping[str, Any],
    *,
    outcome: str,
    streams_present: bool,
) -> None:
    termination_present = "termination" in payload
    if outcome == COMPUTER_EXECUTION_OUTCOME_COMPLETED:
        if not termination_present or not streams_present:
            raise ComputerExecutionContractValidationError(
                "completed computer execution responses require termination and streams."
            )
        if not payload["stdout"]["complete"] or not payload["stderr"]["complete"]:
            raise ComputerExecutionContractValidationError(
                "completed computer execution response streams must be complete."
            )
        return

    if outcome == COMPUTER_EXECUTION_OUTCOME_LAUNCH_FAILED:
        if termination_present or streams_present:
            raise ComputerExecutionContractValidationError(
                "launch_failed computer execution responses forbid termination and streams."
            )
        return

    if outcome == COMPUTER_EXECUTION_OUTCOME_OUTPUT_LIMIT_EXCEEDED:
        if not termination_present or not streams_present:
            raise ComputerExecutionContractValidationError(
                "output_limit_exceeded responses require termination and streams."
            )
        if payload["stdout"]["complete"] and payload["stderr"]["complete"]:
            raise ComputerExecutionContractValidationError(
                "output_limit_exceeded requires at least one incomplete stream."
            )
        return

    if (
        outcome
        in (
            COMPUTER_EXECUTION_OUTCOME_CANCELLED,
            COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
        )
        and termination_present != streams_present
    ):
        raise ComputerExecutionContractValidationError(
            "cancelled and deadline_exceeded responses must be wholly pre-launch or post-launch."
        )


def _response_stream_bytes(payload: Mapping[str, Any], field_name: str) -> bytes | None:
    stream = payload.get(field_name)
    if stream is None:
        return None
    return base64.b64decode(stream["data_base64"], validate=True)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ComputerExecutionContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ComputerExecutionContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ComputerExecutionContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_supported_contract_id(value: Any) -> str:
    if not isinstance(value, str) or value not in _SUPPORTED_CONTRACT_IDS:
        raise ComputerExecutionContractValidationError(
            "computer execution contract_id is unsupported."
        )
    return value if type(value) is str else str.__str__(value)


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise ComputerExecutionContractValidationError(f"{field_name} fields are invalid.")


def _require_allowed_and_required_fields(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    required: frozenset[str],
    field_name: str,
) -> None:
    fields = set(value)
    if fields - allowed or required - fields:
        raise ComputerExecutionContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if not _is_int(value) or value != expected:
        raise ComputerExecutionContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
