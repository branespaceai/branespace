from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
    profile_aware_agent_run_inspection_projection_from_result,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.core import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    AgentRunInspectionResult,
    ProfileAwareAgentRunInspectionResult,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeShutdownEvidence,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.app.services.agents.runs.sequential.http.commands.projections import (
    sequential_http_unavailable_result,
)
from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunMemoryScopeCandidate,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunChallengeToken,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
    parse_sequential_run_prepare_request,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunChallengePreparationState,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_AUTHORITY_SCOPE = "app_home:/private/tmp/brane"
_SHELL_ORIGIN = "http://127.0.0.1:8766"
_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_COMMITMENT = "hmac-sha256:" + ("1" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _prepare_payload(*, web: bool) -> dict[str, object]:
    descriptor = _descriptor()
    return {
        "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "model-a",
        "presenter_session_id": _id(20) if web else None,
        "memory_mode": "disabled",
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": descriptor.resource_reference,
        "computer_cwd": "/tmp",
        "computer_predicates": [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "per_operation" if web else "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/usr/bin/printf",
            }
        ],
        "computer_allowance": 1,
        "delegation_lifetime_seconds": 60,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "endpoint composition"}],
        },
    }


def _challenge_packet_payload(*, web: bool) -> dict[str, object]:
    request = parse_sequential_run_prepare_request(_prepare_payload(web=web))
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=_descriptor(),
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    return dict(packet.to_transport_payload())


def _proof(*, target_kind: str, target_id: str, decision: str) -> WebShellPresenterProof:
    return WebShellPresenterProof(
        presenter_session_id=_id(20),
        target_kind=target_kind,
        target_id=target_id,
        decision=decision,
        target_commitment=_COMMITMENT,
        fingerprint="1" * 16,
        actor_id="local.node.operator",
        authority_scope=_AUTHORITY_SCOPE,
        shell_origin=_SHELL_ORIGIN,
        presenter_nonce=_NONCE,
        issued_at="2026-08-02T10:00:00Z",
        expires_at="2026-08-02T10:01:00Z",
        mac="hmac-sha256:" + ("2" * 64),
    )


class SequentialHttpEndpointCompositionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.execution_lanes = SequentialHttpServerExecutionLanes(start_max_workers=1)

    def tearDown(self) -> None:
        self.execution_lanes.close_after_custody_settlement()

    def test_composition_options_converts_only_one_closed_memory_scope_probe(self) -> None:
        endpoint = _endpoint(
            custody=_Custody(),
            commands=_Commands(),
            execution_lanes=self.execution_lanes,
        )
        service_result = object()
        with (
            patch(
                "branespace.app.server.features.agents.agent_runs.sequential_composition."
                "query_sequential_run_composition_options",
                return_value=service_result,
            ) as query,
            patch(
                "branespace.app.server.features.agents.agent_runs.sequential_composition."
                "sequential_run_composition_options_projection_from_result",
                return_value=None,
            ) as project,
        ):
            result = asyncio.run(
                endpoint.composition_options(
                    authority_scope=_AUTHORITY_SCOPE,
                    agent_provider_id="agent.example",
                    memory_scope_candidates=(("memory.recall", "memory.observe", "scope.one"),),
                )
            )

        self.assertIsNone(result)
        query.assert_called_once()
        candidate = query.call_args.kwargs["memory_scope_candidates"]
        self.assertEqual(
            candidate,
            (
                SequentialRunMemoryScopeCandidate(
                    memory_recall_provider_id="memory.recall",
                    memory_observe_provider_id="memory.observe",
                    memory_scope_id="scope.one",
                ),
            ),
        )
        project.assert_called_once_with(service_result)

        with patch(
            "branespace.app.server.features.agents.agent_runs.sequential_composition."
            "query_sequential_run_composition_options"
        ) as rejected_query:
            rejected = asyncio.run(
                endpoint.composition_options(
                    authority_scope=_AUTHORITY_SCOPE,
                    agent_provider_id="agent.example",
                    memory_scope_candidates=(
                        ("memory.recall", "memory.observe", "scope.one"),
                        ("memory.recall", "memory.observe", "scope.two"),
                    ),
                )
            )
        self.assertIsNone(rejected)
        rejected_query.assert_not_called()

    def test_authority_and_origin_reject_before_body_parsing_or_owner_work(self) -> None:
        custody = _Custody()
        commands = _Commands()
        endpoint = _endpoint(
            custody=custody,
            commands=commands,
            execution_lanes=self.execution_lanes,
        )

        preparation = asyncio.run(
            endpoint.prepare_challenge(
                authority_scope="app_home:/substituted",
                shell_origin="http://127.0.0.1:9999",
                prepare_request_payload={"PRIVATE": object()},
            )
        )
        start = asyncio.run(
            endpoint.start(
                authority_scope="app_home:/substituted",
                idempotency_key="opaque-key",
                challenge_packet_payload={"PRIVATE": object()},
            )
        )
        cancellation = asyncio.run(
            endpoint.cancel(
                authority_scope="app_home:/substituted",
                idempotency_key="opaque-key",
                job_id=_id(3),
                cancel_request_payload={"PRIVATE": object()},
            )
        )
        initial = asyncio.run(
            endpoint.decide_initial_approval(
                authority_scope="app_home:/substituted",
                shell_origin="http://127.0.0.1:9999",
                challenge_id=_id(1),
                decision_payload={"PRIVATE": object()},
            )
        )
        operation = asyncio.run(
            endpoint.decide_computer_operation_approval(
                authority_scope="app_home:/substituted",
                shell_origin="http://127.0.0.1:9999",
                challenge_id=_id(1),
                approval_id=_id(30),
                decision_payload={"PRIVATE": object()},
            )
        )

        self.assertIs(preparation.state, SequentialRunChallengePreparationState.UNAVAILABLE)
        self.assertEqual(start.state.value, "unavailable")
        self.assertEqual(cancellation.state.value, "unavailable")
        self.assertEqual(initial.state.value, "unavailable")
        self.assertIs(
            operation.state,
            SequentialComputerOperationApprovalDecisionState.UNAVAILABLE,
        )
        self.assertEqual(custody.calls, [])
        self.assertEqual(commands.calls, [])

    def test_sync_owner_and_command_work_runs_off_the_event_loop_thread(self) -> None:
        custody = _Custody()
        commands = _Commands()
        endpoint = _endpoint(
            custody=custody,
            commands=commands,
            execution_lanes=self.execution_lanes,
        )
        caller_thread = threading.get_ident()

        preparation = asyncio.run(
            endpoint.prepare_challenge(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin=None,
                prepare_request_payload=_prepare_payload(web=False),
            )
        )
        preparation_with_unselected_origin = asyncio.run(
            endpoint.prepare_challenge(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin=_SHELL_ORIGIN,
                prepare_request_payload=_prepare_payload(web=False),
            )
        )
        start = asyncio.run(
            endpoint.start(
                authority_scope=_AUTHORITY_SCOPE,
                idempotency_key="opaque-start-key",
                challenge_packet_payload=_challenge_packet_payload(web=False),
            )
        )
        cancellation = asyncio.run(
            endpoint.cancel(
                authority_scope=_AUTHORITY_SCOPE,
                idempotency_key="opaque-cancel-key",
                job_id=_id(3),
                cancel_request_payload={
                    "schema_id": "agent.run.cancel_request.sequential_trusted_host.v1",
                    "schema_version": 1,
                    "job_id": _id(3),
                    "run_id": _id(4),
                    "expected_delegation_revision": 1,
                },
            )
        )

        self.assertIs(preparation.state, SequentialRunChallengePreparationState.UNAVAILABLE)
        self.assertIs(
            preparation_with_unselected_origin.state,
            SequentialRunChallengePreparationState.UNAVAILABLE,
        )
        self.assertEqual(start.state.value, "unavailable")
        self.assertEqual(cancellation.state.value, "unavailable")
        self.assertEqual(
            sum(call["operation"] == "prepare" for call in custody.calls),
            2,
        )
        worker_threads = [call["thread_id"] for call in custody.calls + commands.calls]
        self.assertTrue(worker_threads)
        self.assertTrue(all(thread_id != caller_thread for thread_id in worker_threads))

    def test_web_decisions_and_live_query_map_only_closed_results(self) -> None:
        custody = _Custody()
        endpoint = _endpoint(
            custody=custody,
            commands=_Commands(),
            execution_lanes=self.execution_lanes,
        )
        packet = _challenge_packet_payload(web=True)
        initial_proof = _proof(target_kind="run_plan", target_id=_id(1), decision="approve")

        initial = asyncio.run(
            endpoint.decide_initial_approval(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin=_SHELL_ORIGIN,
                challenge_id=_id(1),
                decision_payload={
                    "schema_id": SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
                    "schema_version": 1,
                    "challenge_packet": packet,
                    "decision": "approve",
                    "presenter_proof": initial_proof.to_payload(),
                },
            )
        )
        query = asyncio.run(
            endpoint.pending_computer_operation_approval(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin=None,
                challenge_id=_id(1),
                presenter_session_id=_id(20),
            )
        )
        wrong_origin_query = asyncio.run(
            endpoint.pending_computer_operation_approval(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin="http://localhost:8766",
                challenge_id=_id(1),
                presenter_session_id=_id(20),
            )
        )
        operation_proof = _proof(
            target_kind="computer_operation",
            target_id=_id(30),
            decision="deny",
        )
        decision = asyncio.run(
            endpoint.decide_computer_operation_approval(
                authority_scope=_AUTHORITY_SCOPE,
                shell_origin=_SHELL_ORIGIN,
                challenge_id=_id(1),
                approval_id=_id(30),
                decision_payload={
                    "schema_id": "agent.run.computer_operation_approval_decision.v1",
                    "schema_version": 1,
                    "approval_id": _id(30),
                    "approval_plan_commitment": _COMMITMENT,
                    "decision": "deny",
                    "presenter_proof": operation_proof.to_payload(),
                },
            )
        )

        self.assertEqual(initial.state.value, "unavailable")
        self.assertIs(query.state, SequentialComputerOperationApprovalQueryState.NONE)
        self.assertIs(
            wrong_origin_query.state,
            SequentialComputerOperationApprovalQueryState.UNAVAILABLE,
        )
        self.assertIs(
            decision.state,
            SequentialComputerOperationApprovalDecisionState.UNAVAILABLE,
        )

    def test_http_task_cancellation_does_not_signal_or_redispatch_live_work(self) -> None:
        commands = _BlockingCommands()
        endpoint = _endpoint(
            custody=_Custody(),
            commands=commands,
            execution_lanes=self.execution_lanes,
        )
        self.addCleanup(commands.release.set)

        async def exercise_disconnect() -> None:
            task = asyncio.create_task(
                endpoint.start(
                    authority_scope=_AUTHORITY_SCOPE,
                    idempotency_key="opaque-disconnect-key",
                    challenge_packet_payload=_challenge_packet_payload(web=False),
                )
            )
            self.assertTrue(await asyncio.to_thread(commands.started.wait, 1.0))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            commands.release.set()
            self.assertTrue(await asyncio.to_thread(commands.finished.wait, 1.0))

        asyncio.run(exercise_disconnect())

        self.assertEqual([call["operation"] for call in commands.calls], ["start"])

    @patch(
        "branespace.app.server.features.agents.agent_runs.sequential_execution_lanes."
        "SEQUENTIAL_HTTP_ADMISSION_TIMEOUT_SECONDS",
        0.05,
    )
    def test_bounded_lanes_survive_cross_surface_default_saturation_and_shutdown(
        self,
    ) -> None:
        async def exercise() -> None:
            loop = asyncio.get_running_loop()
            loop.set_default_executor(
                ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="test-tiny-default",
                )
            )
            default_started = threading.Event()
            default_release = threading.Event()
            default_thread_ids: list[int] = []

            def provider_length_default_work() -> None:
                default_thread_ids.append(threading.get_ident())
                default_started.set()
                if not default_release.wait(timeout=2.0):
                    raise RuntimeError("default executor fixture did not release")

            default_work = loop.run_in_executor(None, provider_length_default_work)
            commands = _BlockingCommands()
            custody = _ShutdownCustody(commands)
            lanes = SequentialHttpServerExecutionLanes(
                start_max_workers=1,
                control_max_workers=1,
            )
            endpoint = _endpoint(
                custody=custody,
                commands=commands,
                execution_lanes=lanes,
            )
            computer_shutdown = _ComputerShutdown()
            lifespan = AppServerLifespan(
                mounted_runtime=_LifecycleRuntime(),
                computer_executions=computer_shutdown,
                memory_wake_worker=None,
                sequential_http_challenge_custody=custody,
                sequential_http_execution_lanes=lanes,
            )
            start_task: asyncio.Task[object] | None = None
            decision_task: asyncio.Task[object] | None = None
            stop_task: asyncio.Task[None] | None = None
            try:
                await _wait_for_event(default_started)
                await lifespan.start()
                start_task = asyncio.create_task(
                    endpoint.start(
                        authority_scope=_AUTHORITY_SCOPE,
                        idempotency_key="opaque-saturation-start-key",
                        challenge_packet_payload=_challenge_packet_payload(web=False),
                    )
                )
                await _wait_for_event(commands.started)

                over_capacity_payload = _ExplosiveMapping()
                over_capacity = await asyncio.wait_for(
                    endpoint.start(
                        authority_scope=_AUTHORITY_SCOPE,
                        idempotency_key="opaque-over-capacity-start-key",
                        challenge_packet_payload=over_capacity_payload,
                    ),
                    timeout=0.2,
                )
                self.assertEqual(over_capacity.state.value, "unavailable")
                self.assertFalse(over_capacity_payload.accessed)

                operation_proof = _proof(
                    target_kind="computer_operation",
                    target_id=_id(30),
                    decision="deny",
                )
                decision_task = asyncio.create_task(
                    endpoint.decide_computer_operation_approval(
                        authority_scope=_AUTHORITY_SCOPE,
                        shell_origin=_SHELL_ORIGIN,
                        challenge_id=_id(1),
                        approval_id=_id(30),
                        decision_payload={
                            "schema_id": ("agent.run.computer_operation_approval_decision.v1"),
                            "schema_version": 1,
                            "approval_id": _id(30),
                            "approval_plan_commitment": _COMMITMENT,
                            "decision": "deny",
                            "presenter_proof": operation_proof.to_payload(),
                        },
                    )
                )
                await _wait_for_event(custody.control_started)
                over_capacity_control_payload = _ExplosiveMapping()
                over_capacity_control = await asyncio.wait_for(
                    endpoint.cancel(
                        authority_scope=_AUTHORITY_SCOPE,
                        idempotency_key="opaque-over-capacity-control-key",
                        job_id=_id(3),
                        cancel_request_payload=over_capacity_control_payload,
                    ),
                    timeout=0.2,
                )
                self.assertEqual(over_capacity_control.state.value, "unavailable")
                self.assertFalse(over_capacity_control_payload.accessed)
                custody.control_release.set()
                decision = await asyncio.wait_for(decision_task, timeout=1.0)
                cancellation = await asyncio.wait_for(
                    endpoint.cancel(
                        authority_scope=_AUTHORITY_SCOPE,
                        idempotency_key="opaque-saturation-cancel-key",
                        job_id=_id(3),
                        cancel_request_payload={
                            "schema_id": ("agent.run.cancel_request.sequential_trusted_host.v1"),
                            "schema_version": 1,
                            "job_id": _id(3),
                            "run_id": _id(4),
                            "expected_delegation_revision": 1,
                        },
                    ),
                    timeout=1.0,
                )
                stop_task = asyncio.create_task(lifespan.stop())
                await _wait_for_event(custody.shutdown_finished)

                post_fence_payload = _ExplosiveMapping()
                post_fence = await asyncio.wait_for(
                    endpoint.start(
                        authority_scope=_AUTHORITY_SCOPE,
                        idempotency_key="opaque-post-fence-start-key",
                        challenge_packet_payload=post_fence_payload,
                    ),
                    timeout=0.2,
                )
                self.assertEqual(post_fence.state.value, "unavailable")
                self.assertFalse(post_fence_payload.accessed)

                await asyncio.wait_for(stop_task, timeout=1.0)
                self.assertFalse(default_work.done())
                default_release.set()
                await asyncio.wait_for(default_work, timeout=1.0)
                start_result = await asyncio.wait_for(start_task, timeout=1.0)

                self.assertEqual(decision.state.value, "unavailable")
                self.assertEqual(cancellation.state.value, "unavailable")
                self.assertEqual(start_result.state.value, "unavailable")
                self.assertEqual(
                    [call["operation"] for call in commands.calls].count("start"),
                    1,
                )
                self.assertTrue(lanes._closed)
                start_thread = next(
                    call["thread_id"] for call in commands.calls if call["operation"] == "start"
                )
                cancel_thread = next(
                    call["thread_id"] for call in commands.calls if call["operation"] == "cancel"
                )
                approval_thread = next(
                    call["thread_id"]
                    for call in custody.calls
                    if call["operation"] == "operation_decision"
                )
                self.assertNotEqual(start_thread, cancel_thread)
                self.assertEqual(cancel_thread, approval_thread)
                self.assertNotEqual(cancel_thread, default_thread_ids[0])
                self.assertNotEqual(custody.shutdown_thread_id, start_thread)
                self.assertNotEqual(custody.shutdown_thread_id, cancel_thread)
                self.assertNotEqual(custody.shutdown_thread_id, default_thread_ids[0])
                self.assertNotEqual(
                    computer_shutdown.shutdown_thread_id,
                    default_thread_ids[0],
                )
                self.assertTrue(
                    computer_shutdown.shutdown_thread_name.startswith(
                        "branespace-computer-shutdown"
                    )
                )
                self.assertTrue(lifespan._computer_shutdown_executor_closed)
            finally:
                commands.release.set()
                custody.control_release.set()
                default_release.set()
                if start_task is not None:
                    await asyncio.gather(start_task, return_exceptions=True)
                if stop_task is not None:
                    await asyncio.gather(stop_task, return_exceptions=True)
                if decision_task is not None:
                    await asyncio.gather(decision_task, return_exceptions=True)
                await asyncio.gather(default_work, return_exceptions=True)
                lanes.close_after_custody_settlement()

        asyncio.run(exercise())

    def test_profile_aware_inspection_mapping_is_exact_and_sanitized(self) -> None:
        legacy = AgentRunInspectionResult(
            app_home=Path("/private/tmp/brane"),
            job_id="legacy-job",
            inspection_state="invalid",
            inspection_reason="agent_lifecycle_invalid",
            agent_run_invocation_id=None,
            run_id=None,
            move_id=None,
            child_model_invocation_id=None,
            job_state=None,
            run_state=None,
            move_state=None,
            relation_id=None,
            outer_trace_event_id=None,
            failure_closure_event_id=None,
            errors=("one safe error",),
        )
        legacy_projection = profile_aware_agent_run_inspection_projection_from_result(
            ProfileAwareAgentRunInspectionResult(
                app_home=legacy.app_home,
                job_id=legacy.job_id,
                profile_kind=AgentRunInspectionProfileKind.LEGACY,
                execution_profile=AGENT_RUN_EXECUTION_PROFILE,
                legacy_inspection=legacy,
                sequential_inspection=None,
                reason_code=None,
            )
        )
        unavailable_projection = profile_aware_agent_run_inspection_projection_from_result(
            ProfileAwareAgentRunInspectionResult(
                app_home=Path("/private/tmp/brane"),
                job_id="missing-job",
                profile_kind=AgentRunInspectionProfileKind.UNAVAILABLE,
                execution_profile=None,
                legacy_inspection=None,
                sequential_inspection=None,
                reason_code=AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE,
            )
        )

        self.assertIs(legacy_projection.profile_kind, ProfileAwareAgentRunInspectionKind.LEGACY)
        self.assertEqual(legacy_projection.legacy_payload["errors"], ["one safe error"])
        self.assertIs(
            unavailable_projection.profile_kind,
            ProfileAwareAgentRunInspectionKind.UNAVAILABLE,
        )
        self.assertEqual(
            unavailable_projection.legacy_payload["inspection_reason"],
            "database_unavailable",
        )
        self.assertEqual(
            unavailable_projection.legacy_payload["errors"],
            ["database_unavailable"],
        )

    def test_server_composes_one_runtime_custody_metadata_and_process_gate_graph(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            app = create_server_app(app_home=app_home)

        services = app.state.services
        endpoint = services.sequential_agent_runs_http_endpoint
        lifespan = services.lifespan_startup_service
        custody = endpoint._challenge_custody
        commands = endpoint._command_coordinator
        owner_factory = custody._factory
        executor = owner_factory._executor
        response_factory = custody._response_construction_factory
        response_commands = endpoint._response_construction_command_coordinator

        self.assertIs(custody, lifespan._sequential_http_challenge_custody)
        self.assertIs(endpoint._execution_lanes, lifespan._sequential_http_execution_lanes)
        self.assertIs(endpoint._mounted_runtime, app.state.plugin_runtime)
        self.assertIs(owner_factory._mounted_runtime, app.state.plugin_runtime)
        self.assertIs(commands._classifier, commands._start_preflight_reader)
        self.assertIs(commands._classifier, commands._cancellation_preflight_reader)
        self.assertIs(custody._cancellation_preflight_reader, commands._classifier)
        self.assertIs(executor._classifier, commands._classifier)
        self.assertIs(response_commands._custody, custody)
        self.assertIs(response_factory._mounted_runtime, app.state.plugin_runtime)
        self.assertIs(response_factory._metadata_classifier, commands._classifier)
        self.assertIs(
            response_factory._computer_process_gates,
            services.computer_execution_endpoint._process_gates,
        )
        self.assertIsNot(response_commands._metadata, commands._classifier)
        self.assertEqual(executor._authority_scope, endpoint._authority_scope)
        self.assertEqual(owner_factory._verified_authority_scope, endpoint._authority_scope)
        self.assertEqual(
            response_factory._verified_authority_scope,
            endpoint._authority_scope,
        )
        self.assertIs(
            executor._computer_process_gates,
            services.computer_execution_endpoint._process_gates,
        )
        self.assertIsNone(endpoint._shell_origin)
        self.assertIsNone(owner_factory._presenter_registry)
        self.assertIsNone(owner_factory._shell_origin)
        self.assertEqual(
            type(executor).__name__,
            "ProductionSequentialHttpConsumedRunExecutor",
        )
        self.assertEqual(
            type(response_factory).__name__,
            "ProductionSequentialHttpResponseConstructionChallengeOwnerFactory",
        )

    def test_server_shares_exact_web_presenter_registry_and_origin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_server_app(
                app_home=initialized_home(Path(directory)),
                local_shell_authority_handoff_shell_url=_SHELL_ORIGIN,
            )

        services = app.state.services
        endpoint = services.sequential_agent_runs_http_endpoint
        lifespan = services.lifespan_startup_service
        owner_factory = endpoint._challenge_custody._factory
        bootstrap = services.web_shell_presenter_bootstrap_command

        self.assertEqual(endpoint._shell_origin, _SHELL_ORIGIN)
        self.assertEqual(owner_factory._shell_origin, _SHELL_ORIGIN)
        self.assertEqual(bootstrap._shell_origin, _SHELL_ORIGIN)
        self.assertIs(owner_factory._presenter_registry, bootstrap._registry)
        self.assertIs(owner_factory._presenter_registry, lifespan._web_shell_presenter_registry)
        owner_factory._presenter_registry.close()


class _Custody:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def prepare(self, request: object) -> SequentialHttpChallengePreparationResult:
        self.calls.append({"operation": "prepare", "thread_id": threading.get_ident()})
        return SequentialHttpChallengePreparationResult(
            state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            reason=LocalHttpSequentialRunPreparationReason.UNAVAILABLE,
        )

    def decide_initial_approval(self, *, challenge_id: str, command: object) -> object:
        self.calls.append({"operation": "initial_decision", "thread_id": threading.get_ident()})
        return new_sequential_run_approval_decision_result(
            challenge_id=challenge_id,
            state="unavailable",
        )

    def get_computer_operation_approval(
        self,
        *,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult:
        self.calls.append({"operation": "query", "thread_id": threading.get_ident()})
        return SequentialHttpOperationApprovalQueryResult(
            state=SequentialHttpOperationApprovalQueryState.NONE
        )

    def decide_computer_operation_approval(
        self,
        *,
        challenge_id: str,
        command: object,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        self.calls.append({"operation": "operation_decision", "thread_id": threading.get_ident()})
        return SequentialHttpOperationApprovalDecisionResult(
            approval_id=_id(30),
            state=SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
        )


class _Commands:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def start(self, **kwargs: object) -> object:
        self.calls.append({"operation": "start", "thread_id": threading.get_ident()})
        return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)

    def cancel(self, **kwargs: object) -> object:
        self.calls.append({"operation": "cancel", "thread_id": threading.get_ident()})
        return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.CANCELLATION)


class _BlockingCommands(_Commands):
    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def start(self, **kwargs: object) -> object:
        self.calls.append({"operation": "start", "thread_id": threading.get_ident()})
        self.started.set()
        if not self.release.wait(timeout=1.0):
            raise RuntimeError("test release did not arrive")
        self.finished.set()
        return sequential_http_unavailable_result(AgentRunSequentialCommandNamespace.START)


class _ShutdownCustody(_Custody):
    def __init__(self, commands: _BlockingCommands) -> None:
        super().__init__()
        self._commands = commands
        self.shutdown_thread_id: int | None = None
        self.shutdown_finished = threading.Event()
        self.control_started = threading.Event()
        self.control_release = threading.Event()

    def decide_computer_operation_approval(
        self,
        *,
        challenge_id: str,
        command: object,
    ) -> SequentialHttpOperationApprovalDecisionResult:
        del challenge_id, command
        self.calls.append(
            {
                "operation": "operation_decision",
                "thread_id": threading.get_ident(),
            }
        )
        self.control_started.set()
        if not self.control_release.wait(timeout=1.0):
            raise RuntimeError("control executor fixture did not release")
        return SequentialHttpOperationApprovalDecisionResult(
            approval_id=_id(30),
            state=SequentialHttpOperationApprovalDecisionState.UNAVAILABLE,
        )

    def begin_shutdown(self) -> None:
        return None

    def finish_shutdown(self) -> SequentialHttpChallengeShutdownEvidence:
        self.shutdown_thread_id = threading.get_ident()
        self._commands.release.set()
        if not self._commands.finished.wait(timeout=1.0):
            raise RuntimeError("active start did not settle during shutdown")
        self.shutdown_finished.set()
        return SequentialHttpChallengeShutdownEvidence(
            admission_fenced=True,
            owner_lanes_observed=1,
            owner_threads_closed=1,
            destructive_settlement_failures=0,
        )


class _LifecycleRuntime:
    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


class _ComputerShutdown:
    def __init__(self) -> None:
        self.shutdown_thread_id: int | None = None
        self.shutdown_thread_name = ""

    def begin_shutdown(self) -> None:
        return None

    def finish_shutdown(
        self,
        *,
        timeout_seconds: float,
    ) -> ComputerExecutionProcessGateShutdownResult:
        del timeout_seconds
        self.shutdown_thread_id = threading.get_ident()
        self.shutdown_thread_name = threading.current_thread().name
        return ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.COMPLETE,
            active_http_leases=0,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )


class _ExplosiveMapping(Mapping[str, Any]):
    def __init__(self) -> None:
        self.accessed = False

    def __getitem__(self, _key: str) -> Any:
        self.accessed = True
        raise AssertionError("over-capacity request body was parsed")

    def __iter__(self) -> Iterator[str]:
        self.accessed = True
        raise AssertionError("over-capacity request body was parsed")

    def __len__(self) -> int:
        self.accessed = True
        raise AssertionError("over-capacity request body was parsed")


async def _wait_for_event(event: threading.Event, *, timeout: float = 1.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not event.is_set():
        if loop.time() >= deadline:
            raise TimeoutError("thread event did not arrive")
        await asyncio.sleep(0.005)


def _endpoint(
    *,
    custody: _Custody,
    commands: _Commands,
    execution_lanes: SequentialHttpServerExecutionLanes,
) -> AppSequentialAgentRunsHttpEndpoint:
    return AppSequentialAgentRunsHttpEndpoint(
        app_home=Path("/private/tmp/brane"),
        storage_provider=sqlite_storage_provider(Path("/private/tmp/brane")),
        plugin_source_roots=(),
        mounted_runtime=cast(MountedPluginRuntime, object()),
        authority_scope=_AUTHORITY_SCOPE,
        challenge_custody=cast(Any, custody),
        command_coordinator=cast(Any, commands),
        execution_lanes=execution_lanes,
        shell_origin=_SHELL_ORIGIN,
    )


if __name__ == "__main__":
    unittest.main()
