"""Closed identity and value checks for the sequential computer callback."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import RFC_4122, UUID, uuid4

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveCallbackResult,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
    validate_sequential_computer_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.extensions.runtime import MoveState

from .contracts import (
    SequentialComputerCallbackIdentity,
    SequentialComputerCallbackUnavailable,
    SequentialComputerOperationPreparation,
)
from .facts import (
    KnownSequentialComputerEffect,
    SequentialComputerMoveFacts,
)

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def require_preparation_matches_callback(
    preparation: SequentialComputerOperationPreparation,
    *,
    identity: SequentialComputerCallbackIdentity,
    delegation: SequentialRunDelegation,
) -> None:
    try:
        binding = validate_sequential_computer_binding(preparation.binding)
        policy = preparation.policy
        limits = preparation.limits
        provider_limits = preparation.provider_limits
        descriptor = identity.computer_plan.payload["safe_resource_descriptor"]
        scope = delegation.scope.payload
        descriptor_platform = "windows" if descriptor["platform_family"] == "windows" else "posix"
        descriptor_comparisons = (
            (binding["resource_reference"], descriptor["resource_reference"]),
            (binding["resource_descriptor_revision"], descriptor["descriptor_revision"]),
            (binding["resource_descriptor_digest"], descriptor["descriptor_digest"]),
            (binding["contract_steward_plugin_id"], descriptor["contract_steward_plugin_id"]),
            (binding["contract_id"], descriptor["contract_id"]),
            (binding["contract_digest"], descriptor["contract_digest"]),
            (binding["platform_family"], descriptor_platform),
            (binding["principal_class"], descriptor["principal_class"]),
            (binding["trust_class"], descriptor["trust_class"]),
            (binding["containment"], descriptor["containment"]),
        )
        if (
            type(policy) is not SequentialRunComputerPolicy
            or type(limits) is not SequentialRunComputerLimits
            or type(provider_limits) is not ComputerExecutionLimits
            or revalidate_computer_execution_limits(provider_limits) is not provider_limits
            or provider_limits.payload != descriptor["limits"]
            or sequential_computer_binding_digest(binding) != identity.computer_binding_digest
            or identity.computer_binding_digest != scope["computer_binding_digest"]
            or preparation.physical_resource_lock_id != scope["physical_resource_lock_id"]
            or binding["physical_resource_lock_id"] != preparation.physical_resource_lock_id
            or policy.digest != scope["policy_digest"]
            or limits.digest != scope["limits_digest"]
            or binding["policy_digest"] != policy.digest
            or binding["limits_digest"] != limits.digest
            or preparation.contract_id != binding["contract_id"]
            or any(left != right for left, right in descriptor_comparisons)
        ):
            raise ValueError
    except Exception as exc:
        raise SequentialComputerCallbackUnavailable(
            "binding_changed", "binding_or_authority_changed"
        ) from exc


def require_known_result(
    result: object,
    *,
    facts: SequentialComputerMoveFacts,
    expected_callback_ordinal: int | None,
) -> None:
    if (
        type(result) is not SequentialMoveCallbackResult
        or result.role is not SequentialMoveRole.COMPUTER_EXECUTION
        or result.move.state is not MoveState.COMPLETED
        or type(result.value) is not KnownSequentialComputerEffect
        or result.value.move_id != result.move.id
        or result.value.callback_ordinal != result.callback_ordinal
        or (
            expected_callback_ordinal is not None
            and result.callback_ordinal != expected_callback_ordinal
        )
        or not facts.t1_confirmed
        or not facts.provider_started
        or not facts.t2_attempted
        or not facts.t2_confirmed
        or facts.terminal_delegation is None
        or facts.terminal_operation is None
    ):
        raise SequentialMoveOutcomeUnknown("sequential computer callback result is uncertain.")


def utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime(_TIMESTAMP_FORMAT)


def monotonic_ns() -> int:
    import time

    return time.monotonic_ns()


def new_uuid() -> str:
    return str(uuid4())


def require_uuid(value: object) -> str:
    if type(value) is not str:
        raise ValueError("computer operation id is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("computer operation id is invalid.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("computer operation id is invalid.")
    return value


def timestamp_value(value: object) -> datetime:
    if type(value) is not str:
        raise ValueError("computer callback timestamp is invalid.")
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValueError("computer callback timestamp is invalid.") from exc
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise ValueError("computer callback timestamp is invalid.")
    return parsed


def require_timestamp(value: object) -> str:
    timestamp_value(value)
    assert type(value) is str
    return value
