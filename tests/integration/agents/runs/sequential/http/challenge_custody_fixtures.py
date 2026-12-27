"""Thread-affine challenge owners and exact command fixtures for HTTP custody tests."""

from __future__ import annotations

import tempfile
import threading
from contextlib import suppress
from datetime import UTC, datetime

from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationPreflight,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeCustodyManager,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpLiveControlPublication,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
    SequentialHttpStartCommand,
    SequentialHttpStartPreflight,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
    SequentialHttpLiveInspectionProbe,
    _mint_sequential_http_live_inspection_probe,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    build_sequential_run_prepare_result,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from tests.support.agents.sequential.http_cancellation import (
    FakeSequentialHttpCancellationPreflightReader,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"


_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


_DIGEST_1 = "sha256:" + ("1" * 64)


_DIGEST_3 = "sha256:" + ("3" * 64)


_DIGEST_4 = "sha256:" + ("4" * 64)


_DIGEST_5 = "sha256:" + ("5" * 64)


_DIGEST_6 = "sha256:" + ("6" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _UtcClock:
    def __init__(self, value: datetime) -> None:
        self._lock = threading.Lock()
        self._value = value

    def __call__(self) -> datetime:
        with self._lock:
            return self._value

    def set(self, value: datetime) -> None:
        with self._lock:
            self._value = value


class _Behavior:
    def __init__(
        self,
        preparation: SequentialHttpChallengePreparationResult,
        *,
        block_start: bool = False,
        abandon_failures: int = 0,
        abandon_always_fails: bool = False,
        close_always_fails: bool = False,
        ignore_host_shutdown: bool = False,
        host_shutdown_failures: int = 0,
        start_error: SequentialHttpChallengeStartError | None = None,
    ) -> None:
        self.preparation = preparation
        self.block_start = block_start
        self.abandon_failures = abandon_failures
        self.abandon_always_fails = abandon_always_fails
        self.close_always_fails = close_always_fails
        self.ignore_host_shutdown = ignore_host_shutdown
        self.host_shutdown_failures = host_shutdown_failures
        self.start_error = start_error
        self.lock = threading.Lock()
        self.owner_calls: list[tuple[str, int]] = []
        self.abandon_reasons: list[SequentialHttpChallengeAbandonReason] = []
        self.decide_count = 0
        self.classify_count = 0
        self.start_preflight_count = 0
        self.cancellation_preflight_count = 0
        self.cancel_count = 0
        self.start_count = 0
        self.start_activity_sink = None
        self.abandon_count = 0
        self.close_count = 0
        self.operation_decisions: list[SequentialHttpOperationApprovalDecisionCommand] = []
        self.host_shutdown_count = 0
        self.created = threading.Event()
        self.start_entered = threading.Event()
        self.finish_start = threading.Event()
        self.owner_closed = threading.Event()

    def record_owner_call(self, name: str) -> None:
        with self.lock:
            self.owner_calls.append((name, threading.get_ident()))


class _FakeOwnerFactory:
    def __init__(self, behavior: _Behavior) -> None:
        self.behavior = behavior
        self.lock = threading.Lock()
        self.owners: list[_FakeOwner] = []

    def create_owner(self) -> _FakeOwner:
        owner = _FakeOwner(self.behavior)
        with self.lock:
            self.owners.append(owner)
        self.behavior.record_owner_call("create_owner")
        self.behavior.created.set()
        return owner


class _FakeOwner:
    def __init__(self, behavior: _Behavior) -> None:
        self._behavior = behavior
        self._thread_id = threading.get_ident()

    def _record(self, name: str) -> None:
        if threading.get_ident() != self._thread_id:
            raise AssertionError("owner escaped its challenge-affine lane")
        self._behavior.record_owner_call(name)

    def prepare(
        self,
        _request: SequentialRunPrepareRequest,
    ) -> SequentialHttpChallengePreparationResult:
        self._record("prepare")
        return self._behavior.preparation

    def decide_initial_approval(
        self,
        _command: SequentialHttpInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome:
        self._record("decide_initial_approval")
        with self._behavior.lock:
            self._behavior.decide_count += 1
        return _approved_initial_outcome(self._behavior.preparation)

    def classify_initial_approval(self) -> SequentialHttpInitialApprovalOutcome:
        self._record("classify_initial_approval")
        with self._behavior.lock:
            self._behavior.classify_count += 1
        return _approved_initial_outcome(self._behavior.preparation)

    def preflight_start(
        self,
        _command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpStartIdempotencyInput:
        self._record("preflight_start")
        with self._behavior.lock:
            self._behavior.start_preflight_count += 1
        result = self._behavior.preparation.prepare_result
        if result is None or verified_authority_scope != "app_home:/tmp/brane":
            raise RuntimeError("fixture start authority mismatch")
        return _start_idempotency_input(result)

    def start(
        self,
        _command: SequentialHttpStartCommand,
        *,
        live_control: SequentialHttpLiveControlPublication,
        activity_sink=None,
    ) -> AgentRunSequentialCommandResult:
        self._record("start")
        with self._behavior.lock:
            self._behavior.start_count += 1
            self._behavior.start_activity_sink = activity_sink
        if self._behavior.start_error is not None:
            raise self._behavior.start_error
        live_control.publish(_FakeLiveControl(self._behavior))
        self._behavior.start_entered.set()
        # Home initialization precedes the cancellation signal in this
        # integration path and can legitimately take several seconds as the
        # migration inventory grows. Keep the fake owner alive long enough to
        # test cancellation custody rather than fixture scheduling speed.
        if self._behavior.block_start and not self._behavior.finish_start.wait(10.0):
            raise RuntimeError("test worker did not receive a terminal signal")
        return _start_result()

    def abandon(self, reason: SequentialHttpChallengeAbandonReason) -> None:
        self._record("abandon")
        with self._behavior.lock:
            self._behavior.abandon_count += 1
            attempt = self._behavior.abandon_count
            self._behavior.abandon_reasons.append(reason)
        if self._behavior.abandon_always_fails or attempt <= self._behavior.abandon_failures:
            raise RuntimeError("fixture destructive abandon failure")

    def close(self) -> None:
        self._record("close")
        with self._behavior.lock:
            self._behavior.close_count += 1
        if self._behavior.close_always_fails:
            raise RuntimeError("fixture owner close failure")
        self._behavior.owner_closed.set()


class _FakeLiveControl:
    def __init__(self, behavior: _Behavior) -> None:
        self._behavior = behavior

    @property
    def challenge_id(self) -> str:
        return _id(1)

    @property
    def job_id(self) -> str:
        return _id(3)

    @property
    def run_id(self) -> str:
        return _id(4)

    @property
    def delegation_id(self) -> str:
        return _id(5)

    def inspection_probe(self) -> SequentialHttpLiveInspectionProbe:
        return _mint_sequential_http_live_inspection_probe(
            challenge_id=self.challenge_id,
            invocation_id=_id(2),
            job_id=self.job_id,
            run_id=self.run_id,
            delegation_id=self.delegation_id,
            authority_scope="app_home:/tmp/brane",
            host_generation_id=_id(6),
            worker_generation_id=_id(7),
            prior_effect_or_commit_uncertainty_recorded=False,
        )

    def get_computer_operation_approval(
        self,
        *,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        if presenter_session_id != _id(14):
            raise AssertionError("wrong presenter session")
        return SequentialHttpOperationApprovalQueryResult(
            state=SequentialHttpOperationApprovalQueryState.NONE
        )

    def decide_computer_operation_approval(
        self,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        with self._behavior.lock:
            self._behavior.operation_decisions.append(command)
        return SequentialHttpOperationApprovalDecisionResult(
            approval_id=command.approval_id,
            state=SequentialHttpOperationApprovalDecisionState.APPROVED,
        )

    def cancel(
        self,
        _command: SequentialHttpCancellationCommand,
    ) -> AgentRunSequentialCommandResult:
        with self._behavior.lock:
            self._behavior.cancel_count += 1
        self._behavior.finish_start.set()
        return _cancellation_result()

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancelIdempotencyInput:
        with self._behavior.lock:
            self._behavior.cancellation_preflight_count += 1
        return SequentialHttpCancelIdempotencyInput(
            {
                "command_origin": "local.http",
                "authority_scope": verified_authority_scope,
                "job_id": command.job_id,
                "run_id": command.run_id,
                "delegation_id": self.delegation_id,
                "expected_delegation_revision": command.expected_delegation_revision,
            }
        )

    def request_host_shutdown(self) -> None:
        with self._behavior.lock:
            if self._behavior.host_shutdown_count > self._behavior.host_shutdown_failures:
                return
            self._behavior.host_shutdown_count += 1
            if self._behavior.host_shutdown_count <= self._behavior.host_shutdown_failures:
                return
        if not self._behavior.ignore_host_shutdown:
            self._behavior.finish_start.set()


def _agent_request(goal_text: str = "sensitive owner custody test") -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": goal_text}],
    }


def _predicates(*, web: bool) -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation" if web else "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _prepare_request_payload(
    *,
    web: bool = True,
    memory_mode: str = "disabled",
    goal_text: str = "sensitive owner custody test",
) -> dict[str, object]:
    bound = memory_mode == "bound"
    return {
        "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "example-model",
        "presenter_session_id": _id(14) if web else None,
        "memory_mode": memory_mode,
        "memory_recall_provider_id": "memory.recall.example" if bound else None,
        "memory_observe_provider_id": "memory.observe.example" if bound else None,
        "memory_scope_id": "memory.scope.example" if bound else None,
        "resource_reference": _id(5),
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(web=web),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": _agent_request(goal_text),
    }


def _prepare_request(
    *,
    web: bool,
    memory_mode: str = "disabled",
    goal_text: str = "sensitive owner custody test",
) -> SequentialRunPrepareRequest:
    return SequentialRunPrepareRequest(
        _prepare_request_payload(web=web, memory_mode=memory_mode, goal_text=goal_text)
    )


def _plan_payload(
    *,
    web: bool,
    descriptor_digest: str,
    authority_scope: str = "app_home:/tmp/brane",
    host_generation_id: str | None = None,
    goal_text: str = "sensitive owner custody test",
    resource_reference: str | None = None,
) -> dict[str, object]:
    presenter_id = (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
        if web
        else SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
    )
    approval_method = (
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
        if web
        else SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
    )
    return {
        "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 1,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": host_generation_id or _id(9),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": "local.http",
        "actor_id": "local.node.operator",
        "authority_scope": authority_scope,
        "presenter_id": presenter_id,
        "approval_method": approval_method,
        "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
        "presenter_nonce": _NONCE,
        "presenter_session_id": _id(14) if web else None,
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": _DIGEST_1,
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "disabled",
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": resource_reference or _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(web=web),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": _DIGEST_3,
        "computer_binding_digest": _DIGEST_4,
        "policy_digest": _DIGEST_5,
        "limits_digest": _DIGEST_6,
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "issued_at": "2026-08-02T10:00:00Z",
        "challenge_expires_at": "2026-08-02T10:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": _agent_request(goal_text),
    }


def _prepare_result(
    *,
    web: bool = True,
    authority_scope: str = "app_home:/tmp/brane",
    host_generation_id: str | None = None,
    goal_text: str = "sensitive owner custody test",
) -> SequentialRunPrepareResult:
    descriptor = _descriptor()
    request = _prepare_request(web=web, goal_text=goal_text)
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    plan = SequentialRunDisplayedPlan(
        _plan_payload(
            web=web,
            descriptor_digest=descriptor.descriptor_digest,
            authority_scope=authority_scope,
            host_generation_id=host_generation_id,
            goal_text=goal_text,
            resource_reference=descriptor.resource_reference,
        )
    )
    return build_sequential_run_prepare_result(packet, plan)


def _preparation(*, web: bool) -> SequentialHttpChallengePreparationResult:
    return SequentialHttpChallengePreparationResult(
        state=SequentialRunInitialChallengePreparationState.PREPARED,
        reason=LocalHttpSequentialRunPreparationReason.PREPARED,
        prepare_result=_prepare_result(web=web),
    )


def _approved_initial_outcome(
    preparation: SequentialHttpChallengePreparationResult,
) -> SequentialHttpInitialApprovalOutcome:
    assert preparation.challenge_id is not None
    return SequentialHttpInitialApprovalOutcome(
        result=new_sequential_run_approval_decision_result(
            challenge_id=preparation.challenge_id,
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        ),
        ownership_disposition=SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED,
    )


def _web_proof_payload(
    *,
    target_kind: str,
    target_id: str,
    commitment: str,
    fingerprint: str,
    authority_scope: str = "app_home:/tmp/brane",
    presenter_nonce: str = _NONCE,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": _id(14),
        "target_kind": target_kind,
        "target_id": target_id,
        "decision": "approve",
        "target_commitment": commitment,
        "fingerprint": fingerprint,
        "actor_id": "local.node.operator",
        "authority_scope": authority_scope,
        "shell_origin": "http://127.0.0.1:8766",
        "presenter_nonce": presenter_nonce,
        "issued_at": "2026-08-02T10:00:02Z",
        "expires_at": "2026-08-02T10:05:00Z",
        "mac": "hmac-sha256:" + ("a" * 64),
    }


def _proof(
    *,
    target_kind: str,
    target_id: str,
    commitment: str,
    fingerprint: str,
    authority_scope: str = "app_home:/tmp/brane",
    presenter_nonce: str = _NONCE,
) -> WebShellPresenterProof:
    return WebShellPresenterProof.from_payload(
        _web_proof_payload(
            target_kind=target_kind,
            target_id=target_id,
            commitment=commitment,
            fingerprint=fingerprint,
            authority_scope=authority_scope,
            presenter_nonce=presenter_nonce,
        )
    )


def _initial_command(result: SequentialRunPrepareResult) -> SequentialHttpInitialApprovalCommand:
    return SequentialHttpInitialApprovalCommand(
        challenge_packet=result.challenge_packet,
        decision=SequentialRunApprovalDecisionValue.APPROVE,
        presenter_proof=_proof(
            target_kind="run_plan",
            target_id=result.challenge_packet.challenge_id,
            commitment=result.plan_commitment,
            fingerprint=result.fingerprint,
        ),
    )


def _start_idempotency_input(
    result: SequentialRunPrepareResult,
) -> SequentialHttpStartIdempotencyInput:
    plan = result.plan.payload
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": plan["authority_scope"],
            "challenge_id": plan["challenge_id"],
            "invocation_id": plan["invocation_id"],
            "execution_profile": plan["execution_profile"],
            "binding_digest": plan["agent_binding_digest"],
            "plan_commitment": result.plan_commitment,
        }
    )


def _preflight_start(manager, command, key: str) -> SequentialHttpStartPreflight:
    return manager.preflight_start(
        command=command, verified_authority_scope="app_home:/tmp/brane", idempotency_key=key
    )


def _reserve_start(
    coordinator: SequentialHttpIdempotencyCoordinator,
    preflight: SequentialHttpStartPreflight,
    key: str,
):
    return coordinator.reserve_start(
        value=preflight.idempotency_input,
        idempotency_key=key,
        now="2026-08-02T10:00:03Z",
    )


def _cancellation_command() -> SequentialHttpCancellationCommand:
    return SequentialHttpCancellationCommand(
        job_id=_id(3),
        run_id=_id(4),
        expected_delegation_revision=1,
    )


def _preflight_cancellation(manager, command, key: str) -> SequentialHttpCancellationPreflight:
    return manager.preflight_cancellation(
        command=command, verified_authority_scope="app_home:/tmp/brane", idempotency_key=key
    )


def _reserve_cancellation(
    coordinator: SequentialHttpIdempotencyCoordinator,
    preflight: SequentialHttpCancellationPreflight,
    key: str,
):
    return coordinator.reserve_cancellation(
        value=preflight.idempotency_input,
        idempotency_key=key,
        now="2026-08-02T10:00:04Z",
    )


def _idempotency(tmpdir: str) -> SequentialHttpIdempotencyCoordinator:
    return SequentialHttpIdempotencyCoordinator(
        storage_provider=sqlite_storage_provider(initialized_home(tmpdir))
    )


def _start_preflight_and_reservation(
    manager: SequentialHttpChallengeCustodyManager,
    result: SequentialRunPrepareResult,
    *,
    idempotency_key: str,
):
    preflight = _preflight_start(
        manager, SequentialHttpStartCommand(result.challenge_packet), idempotency_key
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        reservation = _reserve_start(_idempotency(tmpdir), preflight, idempotency_key)
    return preflight, reservation


def _cancellation_preflight_and_reservation(
    manager: SequentialHttpChallengeCustodyManager,
    command: SequentialHttpCancellationCommand,
    *,
    idempotency_key: str,
):
    preflight = _preflight_cancellation(manager, command, idempotency_key)
    with tempfile.TemporaryDirectory() as tmpdir:
        reservation = _reserve_cancellation(_idempotency(tmpdir), preflight, idempotency_key)
    return preflight, reservation


def _operation_command() -> SequentialHttpOperationApprovalDecisionCommand:
    commitment = "hmac-sha256:" + ("b" * 64)
    return SequentialHttpOperationApprovalDecisionCommand(
        approval_id=_id(12),
        approval_plan_commitment=commitment,
        decision=SequentialRunApprovalDecisionValue.APPROVE,
        presenter_proof=_proof(
            target_kind="computer_operation",
            target_id=_id(12),
            commitment=commitment,
            fingerprint="b" * 16,
        ),
    )


def _command_result_payload(*, cancellation: bool) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.command_result.v1",
        "schema_version": 1,
        "state": "cancelled" if cancellation else "failed",
        "lifecycle_present": True,
        "challenge_id": None if cancellation else _id(1),
        "invocation_id": _id(2),
        "job_id": _id(3),
        "run_id": _id(4),
        "delegation_id": _id(5),
        "reason_code": "operator_cancelled" if cancellation else "worker_failed",
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": None,
        "observation_lane_state": "disabled",
    }


def _start_result() -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        _command_result_payload(cancellation=False),
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


def _cancellation_result() -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        _command_result_payload(cancellation=True),
        command_namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
    )


def _manager(
    behavior: _Behavior,
    *,
    clock: _UtcClock | None = None,
    cancellation_preflight_reader: FakeSequentialHttpCancellationPreflightReader | None = None,
    settlement_max_attempts: int = 3,
    shutdown_wait_seconds: float = 0.5,
) -> SequentialHttpChallengeCustodyManager:
    return SequentialHttpChallengeCustodyManager(
        owner_factory=_FakeOwnerFactory(behavior),
        cancellation_preflight_reader=cancellation_preflight_reader
        or FakeSequentialHttpCancellationPreflightReader(delegation_id=_id(5)),
        utc_now=clock or _UtcClock(datetime(2026, 8, 2, 10, 0, 1, tzinfo=UTC)),
        max_wake_seconds=0.01,
        abandon_retry_seconds=0.001,
        settlement_max_attempts=settlement_max_attempts,
        shutdown_wait_seconds=shutdown_wait_seconds,
    )


def _safe_close(manager: SequentialHttpChallengeCustodyManager) -> None:
    with suppress(RuntimeError):
        manager.close()
