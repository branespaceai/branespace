"""Private contracts for one ADR-123 Run-delegated computer callback.

The worker never receives any value from this module.  These values retain the
exact Run, delegation, mounted-resource, and durable-fact custody needed by the
parent process to admit one computer Move without exposing provider selection
or reusable authority to plugin code.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveCallbackResult,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialComputerPlan,
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_computer_executions import (
    SequentialRunComputerExecutionStore,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationStore,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID = "agent.run.sequential.computer_callback_result.v1"
SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES = 3_145_728
SEQUENTIAL_COMPUTER_CALLBACK_UNAVAILABLE_REASON = (
    "sequential agent computer callback is unavailable."
)

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_CALLBACK_REASONS = frozenset(
    {
        "cancelled",
        "authority_denied",
        "binding_changed",
        "unavailable",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
        "protocol_invalid",
    }
)
_FAILURE_CODES = frozenset(
    {
        "binding_or_authority_changed",
        "callback_invalid",
        "computer_admission_invalid",
        "computer_delegation_expired",
        "computer_delegation_exhausted",
        "computer_operation_approval_denied",
        "computer_operation_approval_expired",
        "computer_resource_unavailable",
    }
)


class SequentialComputerCallbackUnavailable(RuntimeError):
    """One sanitized known-fatal callback result before provider uncertainty."""

    __slots__ = ("failure_code", "reason_code")

    def __init__(self, reason_code: str, failure_code: str) -> None:
        if reason_code not in _CALLBACK_REASONS or failure_code not in _FAILURE_CODES:
            raise ValueError("sequential computer callback classification is invalid.")
        self.reason_code = reason_code
        self.failure_code = failure_code
        super().__init__(SEQUENTIAL_COMPUTER_CALLBACK_UNAVAILABLE_REASON)


class SequentialComputerCallbackApprovalCancelled(SequentialComputerCallbackUnavailable):
    """The approval owner verified cancellation before the command was dispatched."""

    __slots__ = ()

    def __init__(self) -> None:
        super().__init__("cancelled", "binding_or_authority_changed")


class SequentialComputerOperationApprovalRequired(RuntimeError):
    """The matched predicate requires ADR-123 T0 before this T1 service."""

    __slots__ = ("predicate_ordinal",)

    def __init__(self, predicate_ordinal: int) -> None:
        if type(predicate_ordinal) is not int or not 1 <= predicate_ordinal <= 16:
            raise ValueError("predicate_ordinal is invalid.")
        self.predicate_ordinal = predicate_ordinal
        super().__init__("sequential computer operation approval is required.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerCallbackIdentity:
    """Content-free Run identity plus the live token-keyed approved plan."""

    invocation_id: str
    job_id: str
    run_id: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    delegation_id: str
    delegation_scope_digest: str
    computer_binding_digest: str
    worker_generation_id: str
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE

    def __post_init__(self) -> None:
        for field_name in (
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "worker_generation_id",
        ):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "authority_scope_schema_id",
        ):
            _require_text(field_name, getattr(self, field_name))
        for field_name in (
            "binding_digest",
            "authority_scope_digest",
            "delegation_scope_digest",
            "computer_binding_digest",
        ):
            _require_digest(field_name, getattr(self, field_name))
        if type(self.computer_plan) is not AgentRunSequentialComputerPlan:
            raise TypeError("computer_plan must be an exact sequential computer plan.")
        if self.execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise ValueError("execution_profile is not a supported sequential profile.")

    def __repr__(self) -> str:
        return "<SequentialComputerCallbackIdentity redacted>"


class SequentialComputerOperationPreparation(Protocol):
    """Fresh one-use resource seal returned by full-composition currentness."""

    @property
    def binding(self) -> Mapping[str, Any]: ...

    @property
    def policy(self) -> SequentialRunComputerPolicy: ...

    @property
    def limits(self) -> SequentialRunComputerLimits: ...

    @property
    def provider_limits(self) -> ComputerExecutionLimits: ...

    @property
    def physical_resource_lock_id(self) -> str: ...

    @property
    def contract_id(self) -> str: ...

    def freeze_into(
        self,
        *,
        handoff: ComputerResourceOperationHandoff,
        durable_quarantined_physical_resource_lock_ids: tuple[str, ...],
    ) -> None: ...

    def operation_request_commitment(
        self,
        *,
        request: ComputerExecutionRequest,
        allowance_ordinal: int,
    ) -> str: ...

    def retain_process_local_quarantine(self) -> None: ...


class SequentialComputerOperationCurrentness(Protocol):
    """Operation-affine currentness and mounted-resource preparation seam."""

    def prepare_computer_operation(
        self,
        *,
        delegation: SequentialRunDelegation,
        run_id: str,
        operation_id: str,
        storage: RunStorage,
    ) -> SequentialComputerOperationPreparation: ...


class SequentialComputerFactsLedger(Protocol):
    """Narrow same-connection event/relation writer and strict readback seam."""

    def require_active(self, scope: TransactionScope) -> None: ...

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event: ...

    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        move_id: str | None = None,
        operation_id: str | None = None,
    ) -> tuple[Event, ...]: ...

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation: ...

    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


class SequentialComputerMoveLifecycle(Protocol):
    """The exact computer entrypoint on the sequential Move lifecycle owner."""

    def invoke_computer_execution[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: object,
        execute_effect: object,
    ) -> SequentialMoveCallbackResult[ValueT]: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerPhaseParticipants:
    """Borrowed ports; they retire with their phase and cannot open an operation."""

    delegations: SequentialRunDelegationStore
    approvals: SequentialComputerOperationApprovalStore
    operations: SequentialRunComputerExecutionStore
    ledger: SequentialComputerFactsLedger
    read_policy: Callable[[TransactionScope], ComputerDelegationPolicy]


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerCallbackPersistence:
    """One Run owner; each operation borrows participants from its exact phase."""

    storage: RunStorage

    def __post_init__(self) -> None:
        if type(self.storage) is not RunStorage:
            raise TypeError("Computer persistence requires its Run storage owner.")

    def for_phase(
        self,
        storage_phase: RunStoragePhase,
        *,
        scope=None,
    ) -> SequentialComputerPhaseParticipants:
        from .ledger import SequentialComputerFactLedgerAdapter

        self.storage.require_phase(storage_phase, scope=scope)
        session = storage_phase.session

        def read_policy(current_scope):
            self.storage.require_phase(storage_phase, scope=current_scope)
            return session.computer_delegation_policy.inspect().policy

        return SequentialComputerPhaseParticipants(
            delegations=session.sequential_delegations,
            approvals=session.sequential_computer_approvals,
            operations=session.sequential_computer_operations,
            ledger=SequentialComputerFactLedgerAdapter(storage_phase=storage_phase),
            read_policy=read_policy,
        )

    @contextmanager
    def read(self, operation):
        with self.storage.read(operation) as phase:
            yield self.for_phase(phase)

    @contextmanager
    def write(self, operation):
        with self.storage.write(operation) as phase:
            yield phase, phase.scope, self.for_phase(phase, scope=phase.scope)

    def require_rolled_back(self, phase, scope):
        if phase is None:
            raise ValueError("Computer write has no rollback receipt.")
        else:
            phase.require_rolled_back()


def computer_move_metadata(
    *,
    identity: SequentialComputerCallbackIdentity,
    binding: Mapping[str, Any],
    delegation_revision_at_admission: int,
    allowance_ordinal: int,
) -> Mapping[str, Any]:
    """Build the exact post-reservation computer Move metadata variant."""

    return AgentRunSequentialMoveMetadata(
        {
            "schema_id": "agent.run.sequential.move_metadata.v1",
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "invocation_id": identity.invocation_id,
            "agent_provider_id": identity.agent_provider_id,
            "agent_provider_plugin_id": identity.agent_provider_plugin_id,
            "execution_profile": identity.execution_profile,
            "binding_digest": identity.binding_digest,
            "authority_scope_schema_id": identity.authority_scope_schema_id,
            "authority_scope_digest": identity.authority_scope_digest,
            "delegation_id": identity.delegation_id,
            "delegation_scope_digest": identity.delegation_scope_digest,
            "delegation_revision_at_admission": delegation_revision_at_admission,
            "move_role": "computer_execution",
            "role_binding_digest": identity.computer_binding_digest,
            "computer_provider_id": binding["provider_id"],
            "computer_provider_plugin_id": binding["provider_plugin_id"],
            "resource_reference": binding["resource_reference"],
            "allowance_ordinal": allowance_ordinal,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    ).payload


def require_running_computer_move(
    move: Move,
    *,
    expected_metadata: Mapping[str, Any],
    run_id: str,
    callback_ordinal: int,
) -> None:
    if (
        type(move) is not Move
        or move.run_id != run_id
        or move.sequence != callback_ordinal
        or move.move_type != "agent.run.computer_execution.v1"
        or move.state is not MoveState.RUNNING
        or move.payload != expected_metadata
    ):
        raise ValueError("running computer Move does not match exact callback custody.")


def validate_run_delegated_request(
    payload: Mapping[str, Any],
    *,
    plan: AgentRunSequentialComputerPlan,
) -> tuple[ComputerExecutionRequest, Mapping[str, Any]]:
    """Close, predicate-match, and cwd-check one worker computer request."""

    contract_id = plan.payload["safe_resource_descriptor"]["contract_id"]
    try:
        request = ComputerExecutionRequest.from_payload(payload, contract_id=contract_id)
    except Exception as exc:
        raise SequentialComputerCallbackUnavailable(
            "protocol_invalid", "computer_admission_invalid"
        ) from exc
    matches = tuple(
        predicate
        for predicate in plan.payload["approved_predicates"]
        if predicate["executable"] == request.executable
    )
    if len(matches) != 1 or request.cwd != plan.payload["approved_cwd"]:
        raise SequentialComputerCallbackUnavailable(
            "protocol_invalid", "computer_admission_invalid"
        )
    return request, matches[0]


def require_delegation_matches_identity(
    delegation: SequentialRunDelegation,
    *,
    identity: SequentialComputerCallbackIdentity,
) -> None:
    if type(delegation) is not SequentialRunDelegation:
        raise SequentialComputerCallbackUnavailable("unavailable", "binding_or_authority_changed")
    scope = delegation.scope.payload
    plan = identity.computer_plan.payload
    if (
        delegation.delegation_id != identity.delegation_id
        or delegation.delegation_scope_digest != identity.delegation_scope_digest
        or scope["invocation_id"] != identity.invocation_id
        or scope["job_id"] != identity.job_id
        or scope["run_id"] != identity.run_id
        or scope["agent_binding_digest"] != identity.binding_digest
        or scope["computer_binding_digest"] != identity.computer_binding_digest
        or scope["computer_output_flow_id"] != plan["computer_output_flow_id"]
        or scope["allowance_total"] != plan["allowance_total"]
        or scope["expires_at"] != plan["delegation_expires_at"]
        or scope["predicate_count"] != len(plan["approved_predicates"])
    ):
        raise SequentialComputerCallbackUnavailable(
            "binding_changed", "binding_or_authority_changed"
        )


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} must be a canonical RFC-4122 UUID.")
    return value


def _require_text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty unpadded text.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError(f"{field_name} must contain Unicode scalar values.")
    if len(value.encode("utf-8")) > 255:
        raise ValueError(f"{field_name} exceeds the identifier limit.")
    return value


def _require_digest(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a canonical sha256 digest.")
    return value


__all__ = [
    "SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES",
    "SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID",
    "SEQUENTIAL_COMPUTER_CALLBACK_UNAVAILABLE_REASON",
    "SequentialComputerCallbackApprovalCancelled",
    "SequentialComputerCallbackIdentity",
    "SequentialComputerCallbackPersistence",
    "SequentialComputerCallbackUnavailable",
    "SequentialComputerFactsLedger",
    "SequentialComputerMoveLifecycle",
    "SequentialComputerOperationApprovalRequired",
    "SequentialComputerOperationCurrentness",
    "SequentialComputerOperationPreparation",
    "computer_move_metadata",
    "require_delegation_matches_identity",
    "require_running_computer_move",
    "validate_run_delegated_request",
]
