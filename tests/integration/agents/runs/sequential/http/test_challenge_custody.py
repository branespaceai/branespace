from __future__ import annotations

import copy
import pickle
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime

from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpCancellationCommand,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeCustodyManager,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerShutdownError,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeStartDisposition,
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
)
from branespace.app.services.agents.runs.sequential.http.challenge.lane import (
    _TypedReply,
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
    AgentRunSequentialCommandResultState,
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
from tests.support.substrate.command_idempotency import initialize_home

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


def _agent_request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": "sensitive owner custody test"}],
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


def _prepare_request(*, web: bool) -> SequentialRunPrepareRequest:
    return SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "agent_provider_id": "agent.example",
            "model_provider_id": "model.example",
            "model_id": "example-model",
            "presenter_session_id": _id(14) if web else None,
            "memory_mode": "disabled",
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": _id(5),
            "computer_cwd": "/tmp",
            "computer_predicates": _predicates(web=web),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "request": _agent_request(),
        }
    )


def _prepare_result(*, web: bool) -> SequentialRunPrepareResult:
    descriptor = _descriptor()
    request = _prepare_request(web=web)
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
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
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "host_generation_id": _id(9),
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.http",
            "actor_id": "local.node.operator",
            "authority_scope": "app_home:/tmp/brane",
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
            "resource_reference": descriptor.resource_reference,
            "resource_descriptor_digest": descriptor.descriptor_digest,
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
            "request": _agent_request(),
        }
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


def _proof(
    *,
    target_kind: str,
    target_id: str,
    commitment: str,
    fingerprint: str,
) -> WebShellPresenterProof:
    return WebShellPresenterProof.from_payload(
        {
            "schema_id": "agent.run.web_shell_presenter_proof.v1",
            "schema_version": 1,
            "presenter_session_id": _id(14),
            "target_kind": target_kind,
            "target_id": target_id,
            "decision": "approve",
            "target_commitment": commitment,
            "fingerprint": fingerprint,
            "actor_id": "local.node.operator",
            "authority_scope": "app_home:/tmp/brane",
            "shell_origin": "http://127.0.0.1:8766",
            "presenter_nonce": _NONCE,
            "issued_at": "2026-08-02T10:00:02Z",
            "expires_at": "2026-08-02T10:05:00Z",
            "mac": "hmac-sha256:" + ("a" * 64),
        }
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


def _start_preflight_and_reservation(
    manager: SequentialHttpChallengeCustodyManager,
    result: SequentialRunPrepareResult,
    *,
    idempotency_key: str,
):
    preflight = manager.preflight_start(
        command=SequentialHttpStartCommand(result.challenge_packet),
        verified_authority_scope="app_home:/tmp/brane",
        idempotency_key=idempotency_key,
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        reservation = SequentialHttpIdempotencyCoordinator(
            home=initialize_home(tmpdir)
        ).reserve_start(
            value=preflight.idempotency_input,
            idempotency_key=idempotency_key,
            now="2026-08-02T10:00:03Z",
        )
    return preflight, reservation


def _cancellation_preflight_and_reservation(
    manager: SequentialHttpChallengeCustodyManager,
    command: SequentialHttpCancellationCommand,
    *,
    idempotency_key: str,
):
    preflight = manager.preflight_cancellation(
        command=command,
        verified_authority_scope="app_home:/tmp/brane",
        idempotency_key=idempotency_key,
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        reservation = SequentialHttpIdempotencyCoordinator(
            home=initialize_home(tmpdir)
        ).reserve_cancellation(
            value=preflight.idempotency_input,
            idempotency_key=idempotency_key,
            now="2026-08-02T10:00:04Z",
        )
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


class SequentialHttpChallengeCustodyTests(unittest.TestCase):
    def test_web_prepare_decide_start_and_live_controls_preserve_owner_affinity(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, block_start=True)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None

        self.assertEqual(manager.prepare(result.challenge_packet.prepare_request), preparation)
        decision = manager.decide_initial_approval(
            challenge_id=result.challenge_packet.challenge_id,
            command=_initial_command(result),
        )
        self.assertIs(decision.state, SequentialRunApprovalDecisionResultState.APPROVED)
        start_preflight, start_reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="web-start-one",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=start_preflight,
                reservation=start_reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            query = manager.get_computer_operation_approval(
                challenge_id=_id(1),
                presenter_session_id=_id(14),
            )
            self.assertIs(query.state, SequentialHttpOperationApprovalQueryState.NONE)
            operation = _operation_command()
            operation_result = manager.decide_computer_operation_approval(
                challenge_id=_id(1),
                command=operation,
            )
            self.assertIs(
                operation_result.state,
                SequentialHttpOperationApprovalDecisionState.APPROVED,
            )
            cancellation_command = SequentialHttpCancellationCommand(
                job_id=_id(3),
                run_id=_id(4),
                expected_delegation_revision=1,
            )
            cancellation_preflight, cancellation_reservation = (
                _cancellation_preflight_and_reservation(
                    manager,
                    cancellation_command,
                    idempotency_key="web-cancel-one",
                )
            )
            cancelled = manager.cancel_run(
                preflight=cancellation_preflight,
                reservation=cancellation_reservation,
            )
            self.assertIs(cancelled.state, AgentRunSequentialCommandResultState.CANCELLED)
            self.assertIs(
                start.result(timeout=1.0).state, AgentRunSequentialCommandResultState.FAILED
            )

        evidence = manager.close()
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.decide_count, 1)
        self.assertEqual(behavior.start_count, 1)
        self.assertEqual(behavior.operation_decisions, [operation])
        owner_thread_ids = {thread_id for _, thread_id in behavior.owner_calls}
        self.assertEqual(len(owner_thread_ids), 1)
        self.assertNotIn(threading.get_ident(), owner_thread_ids)

    def test_null_presenter_cli_cas_is_classified_before_one_use_start(self) -> None:
        preparation = _preparation(web=False)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None

        manager.prepare(result.challenge_packet.prepare_request)
        decision = manager.classify_initial_approval(challenge_id=_id(1))
        self.assertIs(decision.state, SequentialRunApprovalDecisionResultState.APPROVED)
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="cli-approved-start",
        )
        started = manager.start_run(preflight=preflight, reservation=reservation)

        self.assertIs(started.state, AgentRunSequentialCommandResultState.FAILED)
        self.assertEqual(behavior.classify_count, 1)
        self.assertEqual(behavior.decide_count, 0)
        self.assertEqual(behavior.start_count, 1)
        self.assertTrue(manager.close().complete)

    def test_start_lane_forwards_process_local_activity_sink_without_invoking_it(self) -> None:
        preparation = _preparation(web=False)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.classify_initial_approval(challenge_id=_id(1))
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="cli-start-with-activity",
        )

        emitted = []

        def activity_sink(kind, payload) -> None:
            emitted.append((kind, dict(payload)))

        started = manager.start_run(
            preflight=preflight,
            reservation=reservation,
            activity_sink=_bind_sequential_agent_activity_sink(activity_sink),
        )

        self.assertIs(started.state, AgentRunSequentialCommandResultState.FAILED)
        self.assertEqual(emitted, [])
        assert behavior.start_activity_sink is not None
        behavior.start_activity_sink.emit("status", {"message": "forwarded"})
        self.assertEqual(emitted, [("status", {"message": "forwarded"})])

    def test_owner_start_dispositions_survive_the_challenge_lane(self) -> None:
        for disposition in SequentialHttpChallengeStartDisposition:
            with self.subTest(disposition=disposition.value):
                preparation = _preparation(web=True)
                behavior = _Behavior(
                    preparation,
                    start_error=SequentialHttpChallengeStartError(disposition),
                )
                manager = _manager(behavior)
                self.addCleanup(_safe_close, manager)
                result = preparation.prepare_result
                assert result is not None
                manager.prepare(result.challenge_packet.prepare_request)
                manager.decide_initial_approval(
                    challenge_id=result.challenge_packet.challenge_id,
                    command=_initial_command(result),
                )
                preflight, reservation = _start_preflight_and_reservation(
                    manager,
                    result,
                    idempotency_key=f"typed-start-{disposition.value}",
                )

                with self.assertRaises(SequentialHttpChallengeStartError) as raised:
                    manager.start_run(preflight=preflight, reservation=reservation)

                self.assertIs(raised.exception.disposition, disposition)
                self.assertEqual(behavior.start_count, 1)
                self.assertEqual(
                    behavior.abandon_reasons,
                    [SequentialHttpChallengeAbandonReason.START_OUTCOME_UNKNOWN],
                )
                self.assertTrue(manager.close().complete)

    def test_expiry_retries_destructive_abandon_then_closes_and_forgets(self) -> None:
        clock = _UtcClock(datetime(2026, 8, 2, 10, 0, 1, tzinfo=UTC))
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, abandon_failures=1)
        manager = _manager(behavior, clock=clock)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None

        manager.prepare(result.challenge_packet.prepare_request)
        clock.set(datetime(2026, 8, 2, 10, 5, 0, tzinfo=UTC))
        self.assertTrue(behavior.owner_closed.wait(1.0))
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            manager.classify_initial_approval(challenge_id=_id(1))

        evidence = manager.close()
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.abandon_count, 2)
        self.assertEqual(
            behavior.abandon_reasons,
            [
                SequentialHttpChallengeAbandonReason.EXPIRED,
                SequentialHttpChallengeAbandonReason.EXPIRED,
            ],
        )
        self.assertEqual(behavior.close_count, 1)

    def test_split_shutdown_fences_admission_then_settles_prepared_lane(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)

        manager.begin_shutdown()
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            manager.prepare(result.challenge_packet.prepare_request)
        evidence = manager.finish_shutdown()

        self.assertTrue(evidence.complete)
        self.assertEqual(evidence.owner_lanes_observed, 1)
        self.assertEqual(evidence.owner_threads_closed, 1)
        self.assertEqual(
            behavior.abandon_reasons,
            [SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN],
        )
        self.assertTrue(manager.close().complete)

    def test_shutdown_of_claimed_lane_uses_published_control_and_joins(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, block_start=True, host_shutdown_failures=1)
        manager = _manager(behavior)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="shutdown-live-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            manager.begin_shutdown()
            evidence = manager.finish_shutdown()
            with self.assertRaises(SequentialHttpChallengeStartError) as start_error:
                start.result(timeout=1.0)
            self.assertEqual(start_error.exception.disposition.value, "outcome_unknown")
        self.assertTrue(evidence.complete)
        self.assertEqual(behavior.host_shutdown_count, 2)

    def test_shutdown_evidence_blocks_teardown_while_any_owner_thread_is_live(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(
            preparation,
            block_start=True,
            ignore_host_shutdown=True,
        )
        manager = _manager(behavior, shutdown_wait_seconds=0.05)
        self.addCleanup(_safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=_id(1),
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="stubborn-owner-start",
        )

        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            manager.begin_shutdown()
            with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as raised:
                manager.finish_shutdown()
            self.assertEqual(raised.exception.evidence.owner_threads_closed, 0)
            self.assertFalse(raised.exception.evidence.complete)

            behavior.finish_start.set()
            with self.assertRaises(SequentialHttpChallengeStartError) as start_error:
                start.result(timeout=1.0)
            self.assertIs(
                start_error.exception.disposition,
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN,
            )
            self.assertTrue(manager.finish_shutdown().complete)

    def test_new_manager_never_reconstructs_prior_custody_and_values_are_redacted(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation)
        factory = _FakeOwnerFactory(behavior)
        clock = _UtcClock(datetime(2026, 8, 2, 10, 0, 1, tzinfo=UTC))
        first = SequentialHttpChallengeCustodyManager(
            owner_factory=factory,
            cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
                delegation_id=_id(5)
            ),
            utc_now=clock,
            max_wake_seconds=0.01,
            abandon_retry_seconds=0.001,
            shutdown_wait_seconds=0.5,
        )
        second = SequentialHttpChallengeCustodyManager(
            owner_factory=factory,
            cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
                delegation_id=_id(5)
            ),
            utc_now=clock,
            max_wake_seconds=0.01,
            abandon_retry_seconds=0.001,
            shutdown_wait_seconds=0.5,
        )
        self.addCleanup(_safe_close, first)
        self.addCleanup(_safe_close, second)
        result = preparation.prepare_result
        assert result is not None
        returned = first.prepare(result.challenge_packet.prepare_request)

        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            second.classify_initial_approval(challenge_id=_id(1))
        self.assertEqual(len(factory.owners), 1)
        for value in (
            first,
            returned,
            SequentialHttpStartCommand(result.challenge_packet),
            _initial_command(result),
        ):
            self.assertNotIn(_TOKEN, repr(value))
            self.assertNotIn("sensitive owner custody test", repr(value))
        with self.assertRaises(TypeError):
            copy.copy(first)
        with self.assertRaises(TypeError):
            pickle.dumps(first)

        self.assertTrue(first.close().complete)
        self.assertTrue(second.close().complete)

    def test_permanent_abandon_failure_is_bounded_and_returns_fail_closed_evidence(self) -> None:
        preparation = _preparation(web=True)
        behavior = _Behavior(preparation, abandon_always_fails=True)
        manager = _manager(behavior, settlement_max_attempts=2)
        self.addCleanup(_safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)

        started_at = time.monotonic()
        manager.begin_shutdown()
        with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as raised:
            manager.finish_shutdown()
        elapsed = time.monotonic() - started_at

        evidence = raised.exception.evidence
        self.assertLess(elapsed, 0.5)
        self.assertFalse(evidence.complete)
        self.assertTrue(evidence.admission_fenced)
        self.assertEqual(evidence.owner_lanes_observed, 1)
        self.assertEqual(evidence.owner_threads_closed, 1)
        self.assertEqual(evidence.destructive_settlement_failures, 1)
        self.assertEqual(behavior.abandon_count, 2)
        self.assertEqual(behavior.close_count, 1)
        with self.assertRaises(SequentialHttpChallengeOwnerShutdownError) as repeated:
            manager.finish_shutdown()
        self.assertEqual(repeated.exception.evidence, evidence)

    def test_typed_reply_is_one_use_and_never_silently_returns_none(self) -> None:
        reply: _TypedReply[str] = _TypedReply()
        abort = threading.Event()
        reply.set_result("once")

        self.assertEqual(
            reply.take(abort_event=abort, max_wake_seconds=0.01),
            "once",
        )
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            reply.take(abort_event=abort, max_wake_seconds=0.01)

        pending: _TypedReply[str] = _TypedReply()
        abort.set()
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            pending.take(abort_event=abort, max_wake_seconds=0.001)
        pending.set_result("too late")
        with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
            pending.take(abort_event=abort, max_wake_seconds=0.001)


if __name__ == "__main__":
    unittest.main()
