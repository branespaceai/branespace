"""Clock, presenter proof and resource-preparation fixtures for web computer approval."""

from __future__ import annotations

import base64
import hmac
from datetime import UTC, datetime, timedelta
from threading import Lock

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalOwnerIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    _SequentialRunWebPresenterContext,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalPacket,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_for_t1,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
)
from tests.support.computer.service.fixtures import _resource_values

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"


_HANDOFF = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode("ascii")


_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)


_DIGEST_1 = "sha256:" + ("1" * 64)


_DIGEST_2 = "sha256:" + ("2" * 64)


_ORIGIN = "http://127.0.0.1:8766"


_SCOPE = "app_home:/tmp/brane"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _MutableUtc:
    def __init__(self, value: str) -> None:
        self._lock = Lock()
        self.set(value)

    def set(self, value: str) -> None:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        with getattr(self, "_lock", Lock()):
            self._value = parsed

    def __call__(self) -> datetime:
        with self._lock:
            return self._value


class _TimestampSequence:
    def __init__(self, *values: str) -> None:
        self._values = list(values)
        self._lock = Lock()

    def __call__(self) -> str:
        with self._lock:
            if len(self._values) > 1:
                return self._values.pop(0)
            return self._values[0]


class _ProcessGate:
    def is_physical_resource_quarantined(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> bool:
        if physical_resource_lock_id != _DIGEST_1:
            raise ValueError("unexpected physical lock")
        return False


class _WebPreparation:
    def __init__(
        self,
        *,
        operation_id: str,
        context: _SequentialRunWebPresenterContext,
        limits: ComputerExecutionLimits | None = None,
    ) -> None:
        self._operation_id = operation_id
        self._context = context
        self._limits = limits or ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120_000,
            stdout_bytes=786_432,
            stderr_bytes=786_432,
            argument_count=128,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=None,
            command_line_unit="none",
            concurrency=1,
        )

    @property
    def binding(self):
        return {"resource_reference": _id(5)}

    @property
    def provider_limits(self) -> ComputerExecutionLimits:
        return self._limits

    @property
    def physical_resource_lock_id(self) -> str:
        return _DIGEST_1

    @property
    def operation_id(self) -> str:
        return self._operation_id

    @property
    def operation_presenter_session_id(self) -> str:
        return self._context.session.presenter_session_id

    def create_operation_approval(
        self,
        *,
        delegation: SequentialRunDelegation,
        approval_id: str,
        worker_generation_id: str,
        callback_ordinal: int,
        predicate_ordinal: int,
        presenter_nonce: str,
        issued_at: str,
        request: ComputerExecutionRequest,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]:
        commitment = sequential_run_computer_operation_request_commitment(
            challenge_token=_TOKEN,
            operation_id=self._operation_id,
            delegation_id=delegation.delegation_id,
            allowance_ordinal=delegation.next_allowance_ordinal,
            request=request,
        )
        session = self._context.session
        plan = build_sequential_computer_operation_approval_plan(
            delegation=delegation,
            approval_id=approval_id,
            worker_generation_id=worker_generation_id,
            callback_ordinal=callback_ordinal,
            predicate_ordinal=predicate_ordinal,
            operation_id=self._operation_id,
            operation_request_commitment=commitment,
            resource_reference=_id(5),
            presenter_session_id=session.presenter_session_id,
            presenter_nonce=presenter_nonce,
            issued_at=issued_at,
            request=request,
            presenter_session_expires_at=session.expires_at,
        )
        packet = build_sequential_computer_operation_approval_packet(
            plan,
            challenge_token=_TOKEN,
        )
        return packet, new_prepared_sequential_computer_operation_approval(
            packet,
            challenge_token=_TOKEN,
            delegation=delegation,
            presenter_session_expires_at=session.expires_at,
        )

    def validate_operation_approval_for_t1(
        self,
        *,
        approval: SequentialComputerOperationApproval,
        packet: SequentialComputerOperationApprovalPacket,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        observed_at: str,
    ) -> None:
        if packet.plan.payload["operation_id"] != self._operation_id:
            raise ValueError("operation changed")
        validate_sequential_computer_operation_approval_for_t1(
            approval,
            packet=packet,
            delegation=delegation,
            challenge_token=_TOKEN,
            observed_at=observed_at,
            presenter_session_expires_at=self._context.session.expires_at,
        )


def _proof(
    packet: SequentialComputerOperationApprovalPacket,
    *,
    decision: SequentialRunApprovalDecisionValue,
    session_id: str,
    session_key: str,
    commitment: str,
    changes: dict[str, object],
) -> WebShellPresenterProof:
    plan = packet.plan.payload
    issued_at = datetime.strptime(plan["issued_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    proof_expires_at = (issued_at + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    unsigned: dict[str, object] = {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": session_id,
        "target_kind": "computer_operation",
        "target_id": plan["approval_id"],
        "decision": decision.value,
        "target_commitment": commitment,
        "fingerprint": commitment.removeprefix("hmac-sha256:")[:16],
        "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
        "authority_scope": _SCOPE,
        "shell_origin": _ORIGIN,
        "presenter_nonce": plan["presenter_nonce"],
        "issued_at": plan["issued_at"],
        "expires_at": proof_expires_at,
    }
    unsigned.update({key: value for key, value in changes.items() if key != "mac"})
    key = base64.b64decode(session_key + "=", altchars=b"-_")
    mac = "hmac-sha256:" + hmac.digest(key, canonical_json_bytes(unsigned), "sha256").hex()
    if "mac" in changes:
        mac = changes["mac"]
    return WebShellPresenterProof.from_payload({**unsigned, "mac": mac})


def _nonce(octet: int) -> str:
    return base64.urlsafe_b64encode(bytes((octet,)) * 32).rstrip(b"=").decode("ascii")


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/private/web-live-executable",
            "arguments": ["%s", "private-web-operation-argument"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _operation_computer_plan(request, *, descriptor=None, predicates=None):
    if descriptor is None:
        _, _, _, resource = _resource_values(contract_id=request.contract_id)
        descriptor = resource.descriptor
    if predicates is None:
        predicates = [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "per_operation",
                "predicate_kind": "exact_executable",
                "executable": request.executable,
            }
        ]
    return AgentRunSequentialComputerPlan(
        {
            "schema_id": "agent.run.sequential.computer_plan.v1",
            "schema_version": 1,
            "role_alias": "computer",
            "safe_resource_descriptor": descriptor.payload,
            "approved_cwd": request.cwd,
            "approved_predicates": predicates,
            "allowance_total": 2,
            "delegation_expires_at": "2026-07-26T12:10:02Z",
            "principal_class": "current_user",
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "mediated_callbacks_only": True,
            "agent_worker_containment": "none",
        }
    )


def _identity(
    delegation: SequentialRunDelegation,
) -> SequentialComputerOperationApprovalOwnerIdentity:
    return SequentialComputerOperationApprovalOwnerIdentity(
        invocation_id=delegation.scope.invocation_id,
        job_id=delegation.scope.job_id,
        run_id=delegation.scope.run_id,
        delegation_id=delegation.delegation_id,
        worker_generation_id=_id(13),
    )


def _delegation() -> SequentialRunDelegation:
    return new_active_sequential_run_delegation(
        SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": _id(11),
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": "local.http",
                "authority_scope": _SCOPE,
                "challenge_id": _id(1),
                "invocation_id": _id(15),
                "job_id": _id(20),
                "run_id": _id(21),
                "execution_profile": "agent.run.sequential.trusted_host.v1",
                "agent_binding_digest": _DIGEST_1,
                "computer_binding_digest": _DIGEST_2,
                "physical_resource_lock_id": _DIGEST_1,
                "principal_digest": _DIGEST_2,
                "policy_digest": _DIGEST_1,
                "limits_digest": _DIGEST_2,
                "predicate_count": 2,
                "plan_commitment": _PLAN_COMMITMENT,
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "allowance_total": 2,
                "concurrency": 1,
                "issued_at": "2026-07-26T12:00:00Z",
                "approved_at": "2026-07-26T12:00:01Z",
                "consumed_at": "2026-07-26T12:00:02Z",
                "expires_at": "2026-07-26T12:10:02Z",
            }
        )
    )
