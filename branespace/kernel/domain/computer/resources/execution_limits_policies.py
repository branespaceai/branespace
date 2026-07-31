from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
    render_windows_msvcrt_command_line,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    _LIMIT_FIELDS,
    _POLICY_FIELDS,
    _POSIX_PLATFORM_FAMILIES,
    COMPUTER_EXECUTION_DIRECT_ACTOR_ID,
    COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS,
    COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD,
    COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
    COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
    COMPUTER_EXECUTION_DIRECT_PRESENTER_ID,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
    COMPUTER_EXECUTION_LIMITS_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_EXECUTION_MAX_AGGREGATE_ARGUMENT_BYTES,
    COMPUTER_EXECUTION_MAX_ARGUMENT_BYTES,
    COMPUTER_EXECUTION_MAX_ARGUMENT_COUNT,
    COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS,
    COMPUTER_EXECUTION_MAX_STREAM_BYTES,
    COMPUTER_EXECUTION_POLICY_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    ComputerResourceBindingValidationError,
    _closed_object,
    _require_array,
    _require_integer_range,
    _require_literal,
    _require_platform_family,
    _require_sha256,
    _sha256_envelope,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionLimits:
    schema_id: str
    deadline_milliseconds: int
    stdout_bytes: int
    stderr_bytes: int
    argument_count: int
    argument_bytes: int
    aggregate_argument_bytes: int
    command_line_limit: int | None
    command_line_unit: str
    concurrency: int

    def __post_init__(self) -> None:
        _validate_limits_fields(self)

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        platform_family: str | None = None,
    ) -> ComputerExecutionLimits:
        return parse_computer_execution_limits(value, platform_family=platform_family)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_limits_value(self))

    @property
    def digest(self) -> str:
        return computer_execution_limits_digest(self)

    def __repr__(self) -> str:
        return "<Computer execution limits>"


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionDirectPolicy:
    schema_id: str
    profile_id: str
    actor_id: str
    allowed_origins: tuple[str, str]
    risk_class: str
    trust_class: str
    containment: str
    presenter_id: str
    approval_method: str
    challenge_lifetime_seconds: int
    limits_digest: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionDirectPolicy values must be host-sealed.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_policy_value(self))

    @property
    def digest(self) -> str:
        return computer_execution_direct_policy_digest(self)

    def __repr__(self) -> str:
        return "<Computer execution direct policy>"


def parse_computer_execution_limits(
    value: Any,
    *,
    platform_family: str | None = None,
) -> ComputerExecutionLimits:
    payload = _closed_object(value, _LIMIT_FIELDS, "computer execution limits")
    limits = ComputerExecutionLimits(
        schema_id=payload["schema_id"],
        deadline_milliseconds=payload["deadline_milliseconds"],
        stdout_bytes=payload["stdout_bytes"],
        stderr_bytes=payload["stderr_bytes"],
        argument_count=payload["argument_count"],
        argument_bytes=payload["argument_bytes"],
        aggregate_argument_bytes=payload["aggregate_argument_bytes"],
        command_line_limit=payload["command_line_limit"],
        command_line_unit=payload["command_line_unit"],
        concurrency=payload["concurrency"],
    )
    if platform_family is not None:
        _require_limits_platform(limits, _require_platform_family(platform_family))
    return limits


def revalidate_computer_execution_limits(
    value: Any,
    *,
    platform_family: str | None = None,
) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    snapshot = parse_computer_execution_limits(
        value.payload,
        platform_family=platform_family,
    )
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution limits are invalid.")
    return value


def revalidate_computer_execution_request_against_limits(
    request: ComputerExecutionRequest,
    *,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionRequest:
    """Copy and validate one provider request against its sealed limits."""

    if type(request) is not ComputerExecutionRequest:
        raise ComputerResourceBindingValidationError("request must be a ComputerExecutionRequest.")
    if type(limits) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")

    limits_snapshot = parse_computer_execution_limits(limits.payload)
    if limits_snapshot != limits:
        raise ComputerResourceBindingValidationError("computer execution limits are invalid.")
    try:
        request_snapshot = ComputerExecutionRequest.from_payload(
            request.payload,
            contract_id=request.contract_id,
        )
    except ComputerExecutionContractValidationError:
        raise ComputerResourceBindingValidationError(
            "computer execution request is invalid."
        ) from None

    arguments = request_snapshot.arguments
    if len(arguments) > limits_snapshot.argument_count:
        raise ComputerResourceBindingValidationError(
            "computer execution request exceeds the sealed argument count."
        )
    aggregate_argument_bytes = 0
    for argument in arguments:
        argument_bytes = len(argument.encode("utf-8"))
        if argument_bytes > limits_snapshot.argument_bytes:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed per-argument byte limit."
            )
        aggregate_argument_bytes += argument_bytes
        if aggregate_argument_bytes > limits_snapshot.aggregate_argument_bytes:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed aggregate argument byte limit."
            )

    if request_snapshot.contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID:
        if limits_snapshot.command_line_limit is not None:
            raise ComputerResourceBindingValidationError(
                "POSIX computer execution requires a null command-line limit."
            )
    else:
        if limits_snapshot.command_line_limit is None:
            raise ComputerResourceBindingValidationError(
                "Windows computer execution requires a command-line limit."
            )
        try:
            render_windows_msvcrt_command_line(
                request_snapshot,
                maximum_utf16_code_units=limits_snapshot.command_line_limit,
            )
        except ComputerExecutionContractValidationError:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed Windows command-line limit."
            ) from None

    return request_snapshot


def computer_execution_limits_digest(limits: ComputerExecutionLimits) -> str:
    revalidate_computer_execution_limits(limits)
    return _sha256_envelope(
        COMPUTER_EXECUTION_LIMITS_DIGEST_PROTOCOL,
        "limits",
        _limits_value(limits),
    )


def seal_computer_execution_direct_policy(
    *,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionDirectPolicy:
    revalidate_computer_execution_limits(limits)
    return _new_policy(limits_digest=computer_execution_limits_digest(limits))


def parse_computer_execution_direct_policy(
    value: Any,
) -> ComputerExecutionDirectPolicy:
    payload = _closed_object(value, _POLICY_FIELDS, "computer execution direct policy")
    _validate_policy_payload(payload)
    return _new_policy(limits_digest=payload["limits_digest"])


def revalidate_computer_execution_direct_policy(
    value: Any,
) -> ComputerExecutionDirectPolicy:
    if type(value) is not ComputerExecutionDirectPolicy:
        raise ComputerResourceBindingValidationError(
            "policy must be ComputerExecutionDirectPolicy."
        )
    snapshot = parse_computer_execution_direct_policy(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution policy is invalid.")
    return value


def computer_execution_direct_policy_digest(
    policy: ComputerExecutionDirectPolicy,
) -> str:
    revalidate_computer_execution_direct_policy(policy)
    return _sha256_envelope(
        COMPUTER_EXECUTION_POLICY_DIGEST_PROTOCOL,
        "policy",
        _policy_value(policy),
    )


def computer_execution_policy_digest(policy: ComputerExecutionDirectPolicy) -> str:
    """Alias matching the schema's shorter policy-digest terminology."""

    return computer_execution_direct_policy_digest(policy)


def _validate_limits_fields(limits: ComputerExecutionLimits) -> None:
    _require_literal("schema_id", limits.schema_id, COMPUTER_EXECUTION_LIMITS_SCHEMA_ID)
    _require_integer_range(
        "deadline_milliseconds",
        limits.deadline_milliseconds,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS,
    )
    _require_integer_range(
        "stdout_bytes",
        limits.stdout_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_STREAM_BYTES,
    )
    _require_integer_range(
        "stderr_bytes",
        limits.stderr_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_STREAM_BYTES,
    )
    _require_integer_range(
        "argument_count",
        limits.argument_count,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_ARGUMENT_COUNT,
    )
    _require_integer_range(
        "argument_bytes",
        limits.argument_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_ARGUMENT_BYTES,
    )
    aggregate_maximum = min(
        COMPUTER_EXECUTION_MAX_AGGREGATE_ARGUMENT_BYTES,
        limits.argument_count * limits.argument_bytes,
    )
    _require_integer_range(
        "aggregate_argument_bytes",
        limits.aggregate_argument_bytes,
        minimum=limits.argument_bytes,
        maximum=aggregate_maximum,
    )
    _require_integer_range("concurrency", limits.concurrency, minimum=1, maximum=1)
    posix_pair = (None, "none")
    windows_pair = (
        COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT,
        "utf16_code_units",
    )
    if (limits.command_line_limit, limits.command_line_unit) not in {
        posix_pair,
        windows_pair,
    }:
        raise ComputerResourceBindingValidationError(
            "command-line limits do not match an accepted transport."
        )
    if limits.command_line_limit is not None and type(limits.command_line_limit) is not int:
        raise ComputerResourceBindingValidationError(
            "command_line_limit must be an integer or null."
        )
    if type(limits.command_line_unit) is not str:
        raise ComputerResourceBindingValidationError("command_line_unit must be a string.")


def _require_limits_platform(
    limits: ComputerExecutionLimits,
    platform_family: str,
) -> None:
    _validate_limits_fields(limits)
    expected = (
        (None, "none")
        if platform_family in _POSIX_PLATFORM_FAMILIES
        else (COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT, "utf16_code_units")
    )
    if (limits.command_line_limit, limits.command_line_unit) != expected:
        raise ComputerResourceBindingValidationError(
            "command-line limits do not match platform_family."
        )


def _validate_policy_payload(payload: Mapping[str, Any]) -> None:
    _require_literal(
        "schema_id",
        payload["schema_id"],
        COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
    )
    _require_literal("profile_id", payload["profile_id"], COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal("actor_id", payload["actor_id"], COMPUTER_EXECUTION_DIRECT_ACTOR_ID)
    origins = _require_array(payload["allowed_origins"], "allowed_origins")
    if len(origins) != len(COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS):
        raise ComputerResourceBindingValidationError(
            "allowed_origins must contain exactly two values."
        )
    if tuple(origins) != COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS or any(
        type(item) is not str for item in origins
    ):
        raise ComputerResourceBindingValidationError("allowed_origins are invalid.")
    _require_literal("risk_class", payload["risk_class"], COMPUTER_EXECUTION_DIRECT_RISK_CLASS)
    _require_literal("trust_class", payload["trust_class"], COMPUTER_RESOURCE_TRUSTED_HOST)
    _require_literal("containment", payload["containment"], COMPUTER_RESOURCE_CONTAINMENT_NONE)
    _require_literal(
        "presenter_id",
        payload["presenter_id"],
        COMPUTER_EXECUTION_DIRECT_PRESENTER_ID,
    )
    _require_literal(
        "approval_method",
        payload["approval_method"],
        COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD,
    )
    _require_integer_range(
        "challenge_lifetime_seconds",
        payload["challenge_lifetime_seconds"],
        minimum=COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
        maximum=COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
    )
    _require_sha256("limits_digest", payload["limits_digest"])


def _new_policy(*, limits_digest: str) -> ComputerExecutionDirectPolicy:
    policy = object.__new__(ComputerExecutionDirectPolicy)
    values = {
        "schema_id": COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
        "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        "actor_id": COMPUTER_EXECUTION_DIRECT_ACTOR_ID,
        "allowed_origins": COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS,
        "risk_class": COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "presenter_id": COMPUTER_EXECUTION_DIRECT_PRESENTER_ID,
        "approval_method": COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD,
        "challenge_lifetime_seconds": COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
        "limits_digest": _require_sha256("limits_digest", limits_digest),
    }
    for field_name, value in values.items():
        object.__setattr__(policy, field_name, value)
    _validate_policy_payload(_policy_value(policy))
    return policy


def _snapshot_limits(
    value: Any,
    *,
    platform_family: str,
) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    return parse_computer_execution_limits(
        value.payload,
        platform_family=platform_family,
    )


def _limits_value(limits: ComputerExecutionLimits) -> dict[str, Any]:
    return {
        "schema_id": limits.schema_id,
        "deadline_milliseconds": limits.deadline_milliseconds,
        "stdout_bytes": limits.stdout_bytes,
        "stderr_bytes": limits.stderr_bytes,
        "argument_count": limits.argument_count,
        "argument_bytes": limits.argument_bytes,
        "aggregate_argument_bytes": limits.aggregate_argument_bytes,
        "command_line_limit": limits.command_line_limit,
        "command_line_unit": limits.command_line_unit,
        "concurrency": limits.concurrency,
    }


def _policy_value(policy: ComputerExecutionDirectPolicy) -> dict[str, Any]:
    return {
        "schema_id": policy.schema_id,
        "profile_id": policy.profile_id,
        "actor_id": policy.actor_id,
        "allowed_origins": list(policy.allowed_origins),
        "risk_class": policy.risk_class,
        "trust_class": policy.trust_class,
        "containment": policy.containment,
        "presenter_id": policy.presenter_id,
        "approval_method": policy.approval_method,
        "challenge_lifetime_seconds": policy.challenge_lifetime_seconds,
        "limits_digest": policy.limits_digest,
    }
