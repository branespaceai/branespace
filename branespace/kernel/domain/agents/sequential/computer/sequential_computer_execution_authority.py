"""Closed durable computer-execution values for the ADR-123 sequential profile."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_COMPUTER_POLICY_SCHEMA_ID,
    REMOTE_RUN_APPROVAL_METHOD,
    REMOTE_RUN_PRESENTER_ID,
    remote_actor,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    schema,
    sha256,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_EXECUTION_PROFILE,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    parse_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

__all__ = (
    "SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD",
    "SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID",
    "SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_LIMITS_DIGEST_PROTOCOL",
    "SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_COMMITMENT_PROTOCOL",
    "SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_INPUT_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_POLICY_DIGEST_PROTOCOL",
    "SEQUENTIAL_RUN_COMPUTER_POLICY_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPUTER_WARNING_ID",
    "SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD",
    "SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID",
    "SequentialRunComputerExecutionValidationError",
    "SequentialRunComputerLimits",
    "SequentialRunComputerPolicy",
    "seal_sequential_run_computer_policy",
    "sequential_run_computer_limits_digest",
    "sequential_run_computer_limits_from_direct",
    "sequential_run_computer_operation_request_commitment",
    "sequential_run_computer_operation_request_commitment_input",
    "sequential_run_computer_operation_request_commitment_matches",
    "sequential_run_computer_policy_digest",
    "validate_sequential_run_computer_limits_payload",
    "validate_sequential_run_computer_operation_request_commitment_input",
    "validate_sequential_run_computer_policy_payload",
)

SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID = "computer.execute.limits.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_POLICY_SCHEMA_ID = "computer.execute.policy.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_INTENT_SCHEMA_ID = "computer.execute.intent.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_TERMINAL_SCHEMA_ID = "computer.execute.terminal.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID = (
    "computer.execute.operation_record.run_delegated.v1"
)
SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_INPUT_SCHEMA_ID = (
    "computer.execute.operation_request_commitment_input.v1"
)
SEQUENTIAL_RUN_COMPUTER_LIMITS_DIGEST_PROTOCOL = "computer.execute.limits_digest.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_POLICY_DIGEST_PROTOCOL = "computer.execute.policy_digest.run_delegated.v1"
SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_COMMITMENT_PROTOCOL = (
    "computer.execute.operation_request_commitment.hmac_sha256.v1"
)

SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID = "agent.run.presenter.local_cli_controlling_tty.v1"
SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD = "agent.run.approval.controlling_tty_exact_phrase.v1"
SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID = "agent.run.presenter.local_web_shell.v1"
SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD = (
    "agent.run.approval.local_web_shell_explicit_action.v1"
)
SEQUENTIAL_RUN_COMPUTER_WARNING_ID = "agent.run.warning.trusted_host_delegation.v1"

_LIMIT_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "deadline_milliseconds",
        "stdout_bytes",
        "stderr_bytes",
        "argument_count",
        "argument_bytes",
        "aggregate_argument_bytes",
        "command_line_limit",
        "command_line_unit",
        "concurrency",
    }
)
_POLICY_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "profile_id",
        "actor_id",
        "allowed_origins",
        "risk_class",
        "trust_class",
        "containment",
        "principal_class",
        "agent_worker_trust_class",
        "agent_worker_containment",
        "presenter_id",
        "approval_method",
        "warning_id",
        "computer_output_flow_id",
        "limits_digest",
        "predicate_count",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "concurrency",
    }
)

_OPERATION_REQUEST_INPUT_FIELDS = frozenset(
    {"schema_id", "operation_id", "delegation_id", "allowance_ordinal", "request"}
)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_CHALLENGE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)

SequentialRunComputerExecutionValidationError = AgentRunSequentialContractValidationError


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerLimits:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_limits_payload(self.payload),
        )

    @property
    def digest(self) -> str:
        return sequential_run_computer_limits_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerPolicy:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_run_computer_policy_payload(self.payload),
        )

    @property
    def digest(self) -> str:
        return sequential_run_computer_policy_digest(self)


def sequential_run_computer_limits_from_direct(
    limits: ComputerExecutionLimits,
    *,
    platform_family: str,
) -> SequentialRunComputerLimits:
    """Copy, without widening, one exact ADR-122 mounted-resource limit record."""

    if type(limits) is not ComputerExecutionLimits:
        raise SequentialRunComputerExecutionValidationError(
            "limits must be an exact ComputerExecutionLimits value."
        )
    direct_platform = "linux" if platform_family == "posix" else platform_family
    try:
        direct = parse_computer_execution_limits(
            limits.payload,
            platform_family=direct_platform,
        )
    except ComputerResourceBindingValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "direct computer limits are invalid."
        ) from exc
    payload = dict(direct.payload)
    payload["schema_id"] = SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID
    payload["schema_version"] = 1
    return SequentialRunComputerLimits(payload)


def validate_sequential_run_computer_limits_payload(
    value: Any,
    *,
    platform_family: str | None = None,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "sequential computer limits"),
        _LIMIT_FIELDS,
        "sequential computer limits",
    )
    schema(payload, SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID)
    direct_payload = dict(payload)
    direct_payload.pop("schema_version")
    direct_payload["schema_id"] = COMPUTER_EXECUTION_LIMITS_SCHEMA_ID
    direct_platform = "linux" if platform_family == "posix" else platform_family
    try:
        parse_computer_execution_limits(
            direct_payload,
            platform_family=direct_platform,
        )
    except ComputerResourceBindingValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "sequential computer limits do not preserve the ADR-122 grammar."
        ) from exc
    return freeze(payload)


def sequential_run_computer_limits_digest(
    limits: SequentialRunComputerLimits | Mapping[str, Any],
) -> str:
    payload = limits.payload if type(limits) is SequentialRunComputerLimits else limits
    exact = validate_sequential_run_computer_limits_payload(payload)
    return _sha256_envelope(
        protocol=SEQUENTIAL_RUN_COMPUTER_LIMITS_DIGEST_PROTOCOL,
        field_name="limits",
        payload=exact,
    )


def seal_sequential_run_computer_policy(
    *,
    presenter_id: str,
    approval_method: str,
    limits: SequentialRunComputerLimits,
    predicate_count: int,
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    remote_channel=None,
    remote_actor_id=None,
) -> SequentialRunComputerPolicy:
    if type(limits) is not SequentialRunComputerLimits:
        raise SequentialRunComputerExecutionValidationError(
            "limits must be exact sequential Run computer limits."
        )
    if remote_channel is not None:
        if remote_actor_id is not None:
            raise SequentialRunComputerExecutionValidationError("remote actor is ambiguous.")
        remote_actor_id = remote_actor(remote_channel)
    return SequentialRunComputerPolicy(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_POLICY_SCHEMA_ID
            if remote_actor_id is None
            else REMOTE_COMPUTER_POLICY_SCHEMA_ID,
            "schema_version": 1,
            "profile_id": SEQUENTIAL_COMPUTER_EXECUTION_PROFILE,
            "actor_id": SEQUENTIAL_RUN_ACTOR_ID if remote_actor_id is None else remote_actor_id,
            "allowed_origins": ["local.cli", "local.http"]
            if remote_actor_id is None
            else ["remote.channel"],
            "risk_class": "critical",
            "trust_class": "trusted_host",
            "containment": "none",
            "principal_class": "current_user",
            "agent_worker_trust_class": "trusted_local_plugin",
            "agent_worker_containment": "none",
            "presenter_id": presenter_id,
            "approval_method": approval_method,
            "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "limits_digest": limits.digest,
            "predicate_count": predicate_count,
            "computer_allowance": computer_allowance,
            "delegation_lifetime_seconds": delegation_lifetime_seconds,
            "concurrency": 1,
        }
    )


def validate_sequential_run_computer_policy_payload(value: Any) -> Mapping[str, Any]:
    value = strict_json_snapshot(value, "sequential computer policy")
    remote = (
        isinstance(value, Mapping) and value.get("schema_id") == REMOTE_COMPUTER_POLICY_SCHEMA_ID
    )
    payload = exact_object(
        value,
        _POLICY_FIELDS,
        "sequential computer policy",
    )
    schema(
        payload,
        REMOTE_COMPUTER_POLICY_SCHEMA_ID if remote else SEQUENTIAL_RUN_COMPUTER_POLICY_SCHEMA_ID,
    )
    literal("profile_id", payload["profile_id"], SEQUENTIAL_COMPUTER_EXECUTION_PROFILE)
    if remote:
        if (
            type(payload["actor_id"]) is not str
            or re.fullmatch(r"remote\.channel:[0-9a-f]{64}", payload["actor_id"]) is None
        ):
            raise SequentialRunComputerExecutionValidationError("remote actor is invalid.")
    else:
        literal("actor_id", payload["actor_id"], SEQUENTIAL_RUN_ACTOR_ID)
    origins = exact_array(payload["allowed_origins"], "allowed_origins")
    if tuple(origins) != (("remote.channel",) if remote else ("local.cli", "local.http")) or any(
        type(origin) is not str for origin in origins
    ):
        raise SequentialRunComputerExecutionValidationError("allowed_origins are invalid.")
    for field_name, expected in (
        ("risk_class", "critical"),
        ("trust_class", "trusted_host"),
        ("containment", "none"),
        ("principal_class", "current_user"),
        ("agent_worker_trust_class", "trusted_local_plugin"),
        ("agent_worker_containment", "none"),
        ("warning_id", SEQUENTIAL_RUN_COMPUTER_WARNING_ID),
        ("computer_output_flow_id", SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID),
    ):
        literal(field_name, payload[field_name], expected)
    presenter_pair = (payload["presenter_id"], payload["approval_method"])
    accepted_presenters = (
        {(REMOTE_RUN_PRESENTER_ID, REMOTE_RUN_APPROVAL_METHOD)}
        if remote
        else {
            (
                SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
                SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            ),
            (
                SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
                SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            ),
        }
    )
    if presenter_pair not in accepted_presenters:
        raise SequentialRunComputerExecutionValidationError(
            "presenter_id and approval_method are not an accepted pair."
        )
    sha256("limits_digest", payload["limits_digest"])
    integer("predicate_count", payload["predicate_count"], minimum=1, maximum=16)
    integer(
        "computer_allowance", payload["computer_allowance"], minimum=1, maximum=MAX_EXACT_INTEGER
    )
    integer(
        "delegation_lifetime_seconds",
        payload["delegation_lifetime_seconds"],
        minimum=1,
        maximum=MAX_EXACT_INTEGER,
    )
    literal("concurrency", payload["concurrency"], 1)
    return freeze(payload)


def sequential_run_computer_policy_digest(
    policy: SequentialRunComputerPolicy | Mapping[str, Any],
) -> str:
    payload = policy.payload if type(policy) is SequentialRunComputerPolicy else policy
    exact = validate_sequential_run_computer_policy_payload(payload)
    return _sha256_envelope(
        protocol=SEQUENTIAL_RUN_COMPUTER_POLICY_DIGEST_PROTOCOL,
        field_name="policy",
        payload=exact,
    )


def sequential_run_computer_operation_request_commitment_input(
    *,
    operation_id: str,
    delegation_id: str,
    allowance_ordinal: int,
    request: ComputerExecutionRequest,
) -> Mapping[str, Any]:
    exact_request = _revalidate_request(request)
    return freeze(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_INPUT_SCHEMA_ID,
            "operation_id": uuid("operation_id", operation_id),
            "delegation_id": uuid("delegation_id", delegation_id),
            "allowance_ordinal": integer(
                "allowance_ordinal", allowance_ordinal, minimum=1, maximum=MAX_EXACT_INTEGER
            ),
            "request": exact_request.payload,
        }
    )


def validate_sequential_run_computer_operation_request_commitment_input(
    value: Any,
    *,
    contract_id: str,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "operation request commitment input"),
        _OPERATION_REQUEST_INPUT_FIELDS,
        "operation request commitment input",
    )
    literal(
        "schema_id",
        payload["schema_id"],
        SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_INPUT_SCHEMA_ID,
    )
    uuid("operation_id", payload["operation_id"])
    uuid("delegation_id", payload["delegation_id"])
    integer("allowance_ordinal", payload["allowance_ordinal"], minimum=1, maximum=MAX_EXACT_INTEGER)
    try:
        request = ComputerExecutionRequest.from_payload(
            payload["request"],
            contract_id=contract_id,
        )
    except ComputerExecutionContractValidationError as exc:
        raise SequentialRunComputerExecutionValidationError(
            "operation request commitment input carries an invalid request."
        ) from exc
    payload["request"] = request.payload
    return freeze(payload)


def sequential_run_computer_operation_request_commitment(
    *,
    challenge_token: str,
    operation_id: str,
    delegation_id: str,
    allowance_ordinal: int,
    request: ComputerExecutionRequest,
) -> str:
    operation_request = sequential_run_computer_operation_request_commitment_input(
        operation_id=operation_id,
        delegation_id=delegation_id,
        allowance_ordinal=allowance_ordinal,
        request=request,
    )
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_RUN_COMPUTER_OPERATION_REQUEST_COMMITMENT_PROTOCOL,
        "operation_request": operation_request,
    }
    token_bytes = _decode_challenge_token(challenge_token)
    return (
        "hmac-sha256:"
        + hmac.digest(
            token_bytes,
            canonical_json_bytes(envelope),
            "sha256",
        ).hex()
    )


def sequential_run_computer_operation_request_commitment_matches(
    *,
    challenge_token: str,
    operation_id: str,
    delegation_id: str,
    allowance_ordinal: int,
    request: ComputerExecutionRequest,
    operation_request_commitment: str,
) -> bool:
    expected = _require_hmac_sha256(
        "operation_request_commitment",
        operation_request_commitment,
    )
    computed = sequential_run_computer_operation_request_commitment(
        challenge_token=challenge_token,
        operation_id=operation_id,
        delegation_id=delegation_id,
        allowance_ordinal=allowance_ordinal,
        request=request,
    )
    return hmac.compare_digest(
        bytes.fromhex(computed.removeprefix("hmac-sha256:")),
        bytes.fromhex(expected.removeprefix("hmac-sha256:")),
    )


def _revalidate_request(value: Any) -> ComputerExecutionRequest:
    if type(value) is not ComputerExecutionRequest:
        raise SequentialRunComputerExecutionValidationError(
            "request must be an exact ComputerExecutionRequest."
        )
    try:
        snapshot = ComputerExecutionRequest.from_payload(
            value.payload,
            contract_id=value.contract_id,
        )
    except ComputerExecutionContractValidationError as exc:
        raise SequentialRunComputerExecutionValidationError("computer request is invalid.") from exc
    if snapshot != value:
        raise SequentialRunComputerExecutionValidationError("computer request is invalid.")
    return value


def _sha256_envelope(*, protocol: str, field_name: str, payload: Mapping[str, Any]) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": protocol,
        field_name: payload,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _decode_challenge_token(value: Any) -> bytes:
    if type(value) is not str or _CHALLENGE_TOKEN_PATTERN.fullmatch(value) is None:
        raise SequentialRunComputerExecutionValidationError(
            "challenge token must be canonical 32-byte base64url."
        )
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise SequentialRunComputerExecutionValidationError(
            "challenge token must be canonical 32-byte base64url."
        ) from exc
    canonical = base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii")
    if len(decoded) != 32 or canonical != value:
        raise SequentialRunComputerExecutionValidationError(
            "challenge token must be canonical 32-byte base64url."
        )
    return decoded


def _require_hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialRunComputerExecutionValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value
