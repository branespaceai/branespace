"""Immutable delegation-scope checks for sequential computer Move facts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
)


def job_metadata_matches_immutable_delegation_scope(
    *,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
) -> bool:
    """Return whether one exact Job root reproduces its immutable scope."""

    scope = delegation.scope.payload
    initiator = metadata["initiator"]
    binding = metadata["binding"]
    computer = binding["computer_binding"]
    comparisons = (
        (metadata["delegation_id"], delegation.delegation_id),
        (metadata["delegation_scope_digest"], delegation.delegation_scope_digest),
        (metadata["invocation_id"], scope["invocation_id"]),
        (metadata["execution_profile"], scope["execution_profile"]),
        (initiator["actor_id"], scope["actor_id"]),
        (initiator["command_origin"], scope["command_origin"]),
        (metadata["binding_digest"], scope["agent_binding_digest"]),
        (
            sequential_computer_binding_digest(computer),
            scope["computer_binding_digest"],
        ),
        (computer["physical_resource_lock_id"], scope["physical_resource_lock_id"]),
        (computer["principal_digest"], scope["principal_digest"]),
        (computer["policy_digest"], scope["policy_digest"]),
        (computer["limits_digest"], scope["limits_digest"]),
        (metadata["plan_commitment"], scope["plan_commitment"]),
        (binding["computer_output_flow_id"], scope["computer_output_flow_id"]),
    )
    return all(left == right for left, right in comparisons)


def computer_intent_matches_immutable_delegation_scope(
    *,
    intent_payload: Mapping[str, Any],
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
) -> bool:
    """Return whether copied intent/Job facts reproduce immutable scope."""

    scope = delegation.scope.payload
    binding = metadata["binding"]
    computer_binding = binding["computer_binding"]
    policy = intent_payload["policy"]
    comparisons = (
        (intent_payload["actor_id"], scope["actor_id"]),
        (intent_payload["command_origin"], scope["command_origin"]),
        (intent_payload["authority_scope"], scope["authority_scope"]),
        (intent_payload["agent_binding_digest"], scope["agent_binding_digest"]),
        (
            sequential_computer_binding_digest(intent_payload["binding"]),
            scope["computer_binding_digest"],
        ),
        (intent_payload["physical_resource_lock_id"], scope["physical_resource_lock_id"]),
        (computer_binding["principal_digest"], scope["principal_digest"]),
        (computer_binding["policy_digest"], scope["policy_digest"]),
        (computer_binding["limits_digest"], scope["limits_digest"]),
        (policy["predicate_count"], scope["predicate_count"]),
        (policy["computer_allowance"], scope["allowance_total"]),
        (policy["concurrency"], scope["concurrency"]),
        (intent_payload["plan_commitment"], scope["plan_commitment"]),
        (intent_payload["computer_output_flow_id"], scope["computer_output_flow_id"]),
        (scope["execution_profile"], metadata["execution_profile"]),
        (scope["actor_id"], metadata["initiator"]["actor_id"]),
        (scope["command_origin"], metadata["initiator"]["command_origin"]),
    )
    return all(left == right for left, right in comparisons)


def computer_reservation_identity(value: Any) -> tuple[str, str] | None:
    """Return the bounded shared-reservation identity or reject its shape."""

    if value is None:
        return None
    try:
        schema_id = value.operation_schema_id
        operation_id = value.operation_id
    except Exception as exc:
        raise ValueError("computer physical reservation is malformed.") from exc
    if type(schema_id) is not str or type(operation_id) is not str:
        raise ValueError("computer physical reservation is malformed.")
    return schema_id, operation_id
