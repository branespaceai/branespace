"""Standard-Agent preparation, execution and settlement on selected Core storage.

This explicit R&D composition does not admit general PostgreSQL startup. Model
metadata is supplied by a loopback fixture; no external model service is used.
"""

import asyncio
import json
import threading
from contextlib import ExitStack
from dataclasses import replace
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.sequential import compose_sequential_http_commands
from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.core.model_authority import (
    grant_agent_run_model_authority,
    inspect_agent_run_model_authority,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpOperationApprovalDecisionCommand,
)
from branespace.app.services.agents.runs.sequential.http.owner.initial_challenge import (
    abandon_prepared_local_http_sequential_run,
    apply_verified_web_local_http_sequential_run_decision,
)
from branespace.app.services.agents.runs.sequential.http.owner.preparation import (
    _prepare_conversation_local_http_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.computer_executions.direct import queries
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.runs.sequential.admission.test_http_preparation import _proof
from tests.integration.agents.runs.sequential.computer.web_operation_fixtures import (
    _proof as computer_proof,
)
from tests.integration.onboarding import test_selected_provider_preparation as onboarding
from tests.support.agents.sequential.runtime import (
    RESPONSE_CONSTRUCTION_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    _copy_response_construction_provider,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.secrets.recording_vault import RecordingReadWriteVault

SHELL_ORIGIN = "http://127.0.0.1:5173"


class _ExecutionModelHandler(onboarding.fixture._OllamaHandler):
    def do_POST(self):
        if self.path == "/api/show":
            return super().do_POST()
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.server.calls.append(self.path)
        if self.path == "/api/embed":
            self._send_json(
                {
                    "model": onboarding.fixture.MODEL_ID,
                    "embeddings": [[1.0] + [0.0] * 767 for _ in request["input"]],
                    "prompt_eval_count": 1,
                }
            )
        elif self.path in {"/api/generate", "/api/chat"}:
            schema = request.get("format")
            if schema is None and request.get("system"):
                schema = json.loads(request["system"].partition("\n")[2])
            retention = isinstance(schema, dict) and "decision" in schema.get("properties", {})
            answer = (
                {"decision": "decline", "propositions": []}
                if retention
                else {
                    "schema_id": "agentic_engine.action.v1",
                    "schema_version": 1,
                    "action": "final",
                    "output": [
                        {
                            "type": "text",
                            "text": getattr(
                                self.server, "response_text", "Hello from the selected store."
                            ),
                        }
                    ],
                }
            )
            if not retention and getattr(self.server, "computer_request", None) is not None:
                answer = {
                    "schema_id": "agentic_engine.action.v1",
                    "schema_version": 1,
                    "action": "computer.execute",
                    "request": self.server.computer_request,
                }
                self.server.computer_request = None
            self.server.retention_calls += retention
            content = json.dumps(answer)
            if getattr(self.server, "basic_inference", False) and not retention:
                content = self.server.response_text
            summary = '"source_context"' in request.get("prompt", "")
            if summary:
                content = "Remembered conversation facts."
                self.server.summary_calls += 1
            if not retention and getattr(self.server, "invalid_model_response", False):
                content = "invalid-json"
            self._send_json(
                {
                    "model": onboarding.fixture.MODEL_ID,
                    "response": content,
                    **(
                        {"message": {"role": "assistant", "content": content}}
                        if self.path == "/api/chat"
                        else {}
                    ),
                    "done": True,
                    "done_reason": (
                        getattr(self.server, "summary_stop_reason", "stop") if summary else "stop"
                    ),
                    "prompt_eval_count": 1,
                    "eval_count": 1,
                }
            )
        else:
            self.send_error(404)


class _ExecutionModel(onboarding.fixture.ollama_fixture):
    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ExecutionModelHandler)
        # Native request accounting includes the complete Agent instructions.
        self.server.context_window_tokens = 32768
        self.server.calls = []
        self.server.retention_calls = 0
        self.server.summary_calls = 0
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"


class SelectedStandardAgentFixture:
    client = onboarding.SelectedProviderPreparationContract.client
    statistics = None

    def arrange(self, *, response_operator=False):
        self.home = self.home.resolve()
        ensure_home(self.home)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(self.provider, expected_history=history)
        self.roots = onboarding.fixture.stage_first_run_bundle_catalogs(self.home / "catalogs")
        if response_operator:
            _copy_response_construction_provider(self.roots[0])
        self.mounted = load_and_mount_plugin_runtime(
            home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.provider,
            native_stats_repository=self.statistics,
        )
        self.addCleanup(lambda mounted=self.mounted: asyncio.run(mounted.stop()))

    def prepare_case(self, *, model=None, max_moves=3, response_operator=False):
        stack = self.stack = ExitStack()
        self.arrange(response_operator=response_operator)
        self.addCleanup(stack.close)
        url = stack.enter_context(model or onboarding.fixture.ollama_fixture())
        with self.client() as client:
            selection = {
                "provider_key": "ollama",
                "model_id": onboarding.fixture.MODEL_ID,
                "settings": {"base_url": url},
                "secret_values": {},
            }
            result = client.post(
                "/api/v1/onboarding/apply",
                headers=onboarding.fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["state"], "configured")
        if response_operator:
            for command in (install_plugin, enable_plugin, activate_plugin):
                command(
                    home=self.home,
                    plugin_id=RESPONSE_CONSTRUCTION_PLUGIN_ID,
                    plugin_source_roots=self.roots,
                    storage_provider=self.provider,
                    command_origin="local.cli",
                )
            asyncio.run(self.mounted.stop())
            self.mounted = load_and_mount_plugin_runtime(
                home=self.home,
                plugin_source_roots=self.roots,
                storage_provider=self.provider,
                native_stats_repository=self.statistics,
            )
            self.addCleanup(lambda mounted=self.mounted: asyncio.run(mounted.stop()))
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            default = session.presets.get_default()
            basic = self.basic = session.presets.get(default.preset_id)
            default = session.sequential_presets.get_default()
            standard = self.standard = session.sequential_presets.get(default.preset_id)
        authority = self.authority = f"app_home:{self.home}"
        self.generation = self.mounted.computer_resources.host_generation_id
        registry = self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority,
        )
        stack.callback(registry.close)
        self.presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority,
            host_generation_id=self.generation,
        )
        document = standard.document
        authority_selection = dict(
            home=self.home,
            storage_provider=self.provider,
            runtime_snapshot=self.mounted,
            plugin_source_roots=self.roots,
            command_origin="local.http",
            agent_provider_id=document.agent_provider_id,
            expected_agent_provider_plugin_id=document.agent_provider_plugin_id,
            model_provider_id=document.model_provider_id,
            expected_model_provider_plugin_id=document.model_provider_plugin_id,
            model_id=document.model_id,
            preset_id=standard.preset_id,
            expected_preset_revision=standard.revision,
            execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            conversation_authority_agent_provider_id=basic.document.agent_provider_id,
            expected_conversation_authority_agent_provider_plugin_id=(
                basic.document.agent_provider_plugin_id
            ),
            memory_mode=document.memory_mode.value,
            memory_plugin_id=document.memory_plugin_id,
            memory_recall_provider_id=document.memory_recall_provider_id,
            memory_observe_provider_id=document.memory_observe_provider_id,
            memory_scope_id=document.memory_scope_id,
        )
        review = inspect_agent_run_model_authority(**authority_selection)
        digest = next(
            grant.authority_scope_digest
            for grant in review.required_grants
            if grant.kind == "context_compaction"
        )
        granted = grant_agent_run_model_authority(
            **authority_selection,
            actor_id="local.node.operator",
            expected_compaction_scope_digest=digest,
        )
        self.assertTrue(granted.conjunction_active, granted)
        self.save_settings(max_moves=max_moves)
        self.service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.provider,
            execution_storage=PersonalExecutionStorage(
                self.provider, _legacy_allowed=True, statistics=self.statistics
            ),
        )
        created = self.service.create_session(
            command_origin="local.http", authority_scope=authority, idempotency_key="create"
        )
        self.runner = ProductionAgentSessionSequentialRunner(
            app_home=self.home,
            authority_scope=authority,
            host_generation_id=self.generation,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=registry,
            runtime_snapshot=self.mounted.loading_result,
            computer_resources=self.mounted.computer_resources,
            challenge_custody=SimpleNamespace(prepare_conversation=self.prepare_conversation),
            command_coordinator=None,
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
        )
        self.service.submit_turn(
            session_id=created.session.session_id,
            preset_id=basic.preset_id,
            preset_revision=basic.revision,
            sequential_preset_id=standard.preset_id,
            sequential_preset_revision=standard.revision,
            model_id=None,
            text_blocks=("Hello.",),
            command_origin="local.http",
            authority_scope=authority,
            idempotency_key="submit",
            web_presenter_session_id=self.presenter.presenter_session_id,
            web_presenter_preacceptance=self.require_presenter,
            run_defaults={
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "response_operators": None,
            },
        )
        self.claimed = self.service.claim_next_turn(generation_id=self.generation)
        self.assertIsNotNone(self.claimed)
        self.runtime_scope = self.mounted.open_operation_scope()
        stack.callback(self.runtime_scope.revoke)
        self.workspace = AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=self.claimed.turn_id, attachments=()
        )
        self.prepared_result = None

    def compose_commands(self):
        gates = ComputerExecutionProcessGates()
        self.stack.callback(gates.finish_shutdown, timeout_seconds=5)
        self.stack.callback(gates.begin_shutdown)
        capture = AgentModelInputCaptureStore()
        self.stack.callback(capture.close)
        capture.enable(self.standard.preset_id, self.standard.revision)
        custody, coordinator, handoff, response_commands = compose_sequential_http_commands(
            app_home=self.home,
            source_roots=self.roots,
            mounted_runtime=self.mounted,
            authority_scope=self.authority,
            computer_execution_process_gates=gates,
            web_shell_presenter_registry=self.registry,
            trusted_shell_origin=SHELL_ORIGIN,
            model_input_capture=capture,
        )
        self.stack.callback(custody.close)
        self.response_commands = response_commands
        self.runner._challenge_custody = custody
        self.runner._command_coordinator = coordinator
        self.runner._generated_artifact_handoff = handoff

        return custody, capture

    def execute_standard(self, *, invalid_model_response=False, computer_decision=None):
        model = _ExecutionModel()
        self.prepare_case(model=model, max_moves=3 if computer_decision is None else 8)
        model.server.invalid_model_response = invalid_model_response
        custody, capture = self.compose_commands()

        def invoke():
            return self.runner.invoke(
                claimed=self.claimed,
                goal_text_blocks=("Hello.",),
                artifact_blocks=(),
                conversation_history=AgentRunConversationHistorySource(
                    messages=(), truncated=False
                ),
                workspace=self.workspace,
                activity_sink=lambda *_: None,
            )

        if computer_decision is None:
            result = invoke()
        else:
            result = self.execute_computer(model, custody, invoke, computer_decision)
        return result, model, capture

    def prepare_response_construction(self, *, response_operator=False):
        model = _ExecutionModel()
        self.prepare_case(model=model, response_operator=response_operator)
        document = self.standard.document
        custody, _ = self.compose_commands()
        client = self.computer_client(custody)
        resources = self.mounted.computer_resources
        quarantine_ids = queries.durable_quarantined_computer_resource_lock_ids(
            home=self.home, storage_provider=self.provider
        )
        resource_reference = resources.resolve_current_resource_reference_for_selection(
            selection_id=document.computer_selection_id,
            durable_quarantined_physical_resource_lock_ids=quarantine_ids,
        )
        headers = {"Authorization": "Bearer fixture", "Origin": SHELL_ORIGIN}
        response = client.post(
            "/api/v1/agent-runs/sequential/challenges",
            headers=headers,
            json={
                "schema_id": "agent.run.prepare_request.sequential_trusted_host.v2",
                "schema_version": 2,
                "agent_provider_id": document.agent_provider_id,
                "model_provider_id": document.model_provider_id,
                "model_id": document.model_id,
                "presenter_session_id": self.presenter.presenter_session_id,
                "memory_mode": document.memory_mode.value,
                "memory_recall_provider_id": document.memory_recall_provider_id,
                "memory_observe_provider_id": document.memory_observe_provider_id,
                "memory_scope_id": document.memory_scope_id,
                "resource_reference": resource_reference,
                "computer_cwd": str(self.workspace.work),
                "computer_predicates": [
                    {
                        "schema_id": "computer.execute.predicate.run_delegated.v1",
                        "schema_version": 1,
                        "predicate_ordinal": 1,
                        "approval_requirement": "per_operation",
                        "predicate_kind": "exact_executable",
                        "executable": "/usr/bin/env",
                    }
                ],
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "request": {"schema_version": 1, "goal": [{"type": "text", "text": "Hello."}]},
                "response_construction_selection": {
                    "schema_id": "agent.run.sequential.response_construction_selection.v1",
                    "schema_version": 1,
                    "operator_provider_ids": [RESPONSE_CONSTRUCTION_PROVIDER_ID]
                    if response_operator
                    else [],
                },
            },
        )
        self.assertEqual(response.status_code, 201, "selected v2 HTTP preparation failed")
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return client, response.json(), model, headers

    def execute_computer(self, model, custody, invoke, decision):
        model.server.computer_request = {
            "schema_version": 1,
            "executable": "/usr/bin/env",
            "arguments": [
                "/bin/sh",
                "-c",
                getattr(self, "computer_command", "printf executed >> approval-effect.txt"),
            ],
            "cwd": str(self.workspace.work),
        }
        outcomes, failures = [], []
        finished = threading.Event()
        client = self.computer_client(custody)

        def run():
            try:
                outcomes.append(invoke())
            except BaseException as error:
                failures.append(error)
            finally:
                finished.set()

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        try:
            packet = None
            for _ in range(1500):
                if model.server.computer_request is None:
                    try:
                        query = self.runner.pending_operation(
                            turn_id=self.claimed.turn_id,
                            presenter_session_id=self.presenter.presenter_session_id,
                        )
                    except SequentialHttpChallengeOwnerUnavailableError:
                        query = None
                    if query is not None and query.state.value == "pending":
                        packet = query.packet
                        break
                if finished.wait(0.02):
                    break
            if failures:
                raise failures[0]
            self.assertIsNotNone(packet, outcomes)
            self.assertFalse((self.workspace.work / "approval-effect.txt").exists())
            challenge_id = self.runner.challenge_id_for_turn(turn_id=self.claimed.turn_id)
            route = f"/api/v1/agent-runs/sequential/challenges/{challenge_id}"
            headers = {"Origin": SHELL_ORIGIN, **onboarding.fixture.AUTHORIZATION}
            response = client.get(
                route + "/computer-operation-approval",
                headers={
                    **headers,
                    "Branespace-Presenter-Session-Id": self.presenter.presenter_session_id,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["state"], "pending")
            self.assertIn("no-store", response.headers["cache-control"])
            if decision == "cancel":
                return self.cancel_pending_computer(client, packet, outcomes, failures, finished)
            command = SequentialHttpOperationApprovalDecisionCommand(
                schema_id="agent.run.computer_operation_approval_decision.v1",
                schema_version=1,
                approval_id=packet.plan.payload["approval_id"],
                approval_plan_commitment=packet.approval_plan_commitment,
                decision=decision,
                presenter_proof=computer_proof(
                    packet,
                    decision=decision,
                    session_id=self.presenter.presenter_session_id,
                    session_key=self.presenter.presenter_session_key,
                    commitment=packet.approval_plan_commitment,
                    changes={
                        "authority_scope": self.authority,
                        "shell_origin": SHELL_ORIGIN,
                        "expires_at": packet.plan.payload["expires_at"],
                    },
                ),
            )
            payload = {
                "schema_id": command.schema_id,
                "schema_version": command.schema_version,
                "approval_id": command.approval_id,
                "approval_plan_commitment": command.approval_plan_commitment,
                "decision": decision.value,
                "presenter_proof": command.presenter_proof.to_payload(),
            }
            decision_route = (
                route + f"/computer-operation-approvals/{command.approval_id}/decisions"
            )
            rejected = client.post(
                decision_route,
                headers=headers,
                json={
                    **payload,
                    "presenter_proof": {
                        **payload["presenter_proof"],
                        "mac": "hmac-sha256:" + "0" * 64,
                    },
                },
            )
            self.assertEqual(rejected.json()["state"], "unavailable")
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                pending = storage.sequential_computer_approvals.get_by_id(command.approval_id)
                self.assertEqual(pending.state.value, "prepared")
            self.assertFalse((self.workspace.work / "approval-effect.txt").exists())
            decided = client.post(decision_route, headers=headers, json=payload)
            if getattr(self, "lose_approval_ack", False):
                self.assertEqual(decided.status_code, 503, decided.text)
                self.assertEqual(decided.json()["state"], "outcome_unknown")
            else:
                self.assertEqual(decided.status_code, 200, decided.text)
                self.assertEqual(
                    decided.json()["state"], "approved" if decision.value == "approve" else "denied"
                )
            replay = client.post(decision_route, headers=headers, json=payload)
            self.assertIn(replay.json()["state"], {"already_decided", "unavailable"})
            self.assertTrue(finished.wait(30), "computer Run did not settle")
            if failures:
                raise failures[0]
            self.assertEqual(len(outcomes), 1)
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                self.computer_approval = storage.sequential_computer_approvals.get_by_id(
                    command.approval_id
                )
            return outcomes[0]
        finally:
            if not finished.is_set():
                custody.close()
            worker.join(5)
            self.assertFalse(worker.is_alive(), "computer Run owner did not close")

    def computer_client(self, custody):
        lanes = SequentialHttpServerExecutionLanes(start_max_workers=1, control_max_workers=1)
        self.stack.callback(lanes.close_after_custody_settlement)
        endpoint = AppSequentialAgentRunsHttpEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            authority_scope=self.authority,
            challenge_custody=custody,
            command_coordinator=self.runner._command_coordinator,
            response_construction_command_coordinator=self.response_commands,
            execution_lanes=lanes,
            shell_origin=SHELL_ORIGIN,
        )
        self.other_run_control = Mock()
        return self.stack.enter_context(
            TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(KernelStatus(checks=())),
                        local_http_command_authority_verifier=FakeAuthorityVerifier(
                            authority_scope=self.authority
                        ),
                        sequential_agent_runs_http_endpoint=endpoint,
                        agent_session_endpoint=AppAgentSessionEndpoint(
                            service=self.service,
                            worker=None,
                            sequential_control=self.runner,
                            function_tool_control=self.other_run_control,
                        ),
                    )
                )
            )
        )

    def cancel_pending_computer(self, client, packet, outcomes, failures, finished):
        session_id = self.claimed.conversation_id
        turn_id = self.claimed.turn_id
        path = f"/api/v1/agent-sessions/{session_id}/turns/{turn_id}/cancel"
        headers = {
            "Origin": SHELL_ORIGIN,
            "Idempotency-Key": "cancel-pending-computer",
            **onboarding.fixture.AUTHORIZATION,
        }
        runner = self.runner
        coordinator = type(runner._command_coordinator)
        deliver = type(runner).notify_durable_cancellation_request

        def deliver_after_refusal_checks(owner, *, session_id, turn_id):
            active = owner._challenge_by_turn[turn_id]
            other = str(uuid4())
            deliver(owner, session_id=other, turn_id=turn_id)
            deliver(owner, session_id=session_id, turn_id=other)
            with patch.dict(
                owner._challenge_by_turn, {turn_id: replace(active, invocation_id=other)}
            ):
                deliver(owner, session_id=session_id, turn_id=turn_id)
            deliver(owner, session_id=session_id, turn_id=turn_id)

        with (
            patch.object(
                coordinator, "cancel", autospec=True, side_effect=coordinator.cancel
            ) as cancel,
            patch.object(
                type(runner),
                "notify_durable_cancellation_request",
                autospec=True,
                side_effect=deliver_after_refusal_checks,
            ) as notified,
        ):
            # A parked approval without the durable Stop has no cancellation authority.
            deliver(runner, session_id=session_id, turn_id=turn_id)
            cancel.assert_not_called()
            response = client.post(path, headers=headers)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertFalse(response.json()["duplicate"])
            self.assertEqual(response.json()["turn"]["turn_id"], turn_id)
            self.assertEqual(response.json()["turn"]["state"], "cancellation_requested")
            duplicate = client.post(path, headers=headers)
            self.assertEqual(duplicate.status_code, 202, duplicate.text)
            self.assertTrue(duplicate.json()["duplicate"])
            notified.assert_called_once()
            cancel.assert_called_once()
            self.other_run_control.notify_durable_cancellation_request.assert_not_called()
        self.assertTrue(finished.wait(30), "cancelled computer Run did not settle")
        if failures:
            raise failures[0]
        self.assertEqual(len(outcomes), 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            delegation = storage.sequential_delegations.get(packet.plan.payload["delegation_id"])
            self.assertEqual(
                storage.runtime.get_job(delegation.scope.job_id).state.value, "cancelled"
            )
            self.assertEqual(
                storage.runtime.get_run(delegation.scope.run_id).state.value, "cancelled"
            )
        return outcomes[0]

    def record_failed_turn(self, result):
        settled = self.service.fail_turn(
            claimed=self.claimed,
            generation_id=self.generation,
            reason_code=result.reason_code,
            reason="The standard Agent did not complete.",
            outcome_unknown=result.outcome_unknown,
            agent_run_invocation_id=result.agent_run_invocation_id,
            job_id=result.job_id,
            run_id=result.run_id,
        )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.turns.get(self.claimed.turn_id), settled)
            self.assertEqual(settled.state.value, result.state)
            self.assertIsNone(settled.output_message_id)

    def assert_no_computer_effect(self, result):
        self.assertFalse((self.workspace.work / "approval-effect.txt").exists())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(
                storage.sequential_computer_operations.read_operations_for_run(
                    run_id=result.run_id, limit=10
                ),
                (),
            )

    def require_presenter(self, limits):
        selected = self.runner.resolve_presenter_session_for_turn_submission(
            web_presenter_session_id=self.presenter.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            authority_scope=self.authority,
            delegation_lifetime_seconds=limits.delegation_lifetime_seconds,
        )
        self.assertEqual(selected, self.presenter.presenter_session_id)

    def prepare_conversation(self, request, *, artifact_inputs):
        value = request.payload
        self.prepared_result = _prepare_conversation_local_http_sequential_run(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            runtime_scope=self.runtime_scope,
            vault=RecordingReadWriteVault(),
            verified_authority_scope=self.authority,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=self.registry,
            presenter_session_id=value["presenter_session_id"],
            agent_provider_id=value["agent_provider_id"],
            model_provider_id=value["model_provider_id"],
            model_id=value["model_id"],
            memory_selectors=tuple(
                value[name]
                for name in (
                    "memory_recall_provider_id",
                    "memory_observe_provider_id",
                    "memory_scope_id",
                )
            ),
            resource_reference=value["resource_reference"],
            computer_cwd=value["computer_cwd"],
            computer_predicates=value["computer_predicates"],
            computer_allowance=value["computer_allowance"],
            delegation_lifetime_seconds=value["delegation_lifetime_seconds"],
            request_payload=value["request"],
            contextual_artifact_inputs=artifact_inputs,
            native_tool_selectors=(None, None),
        )
        prepared = self.prepared_result.prepared
        if prepared is not None:
            self.stack.callback(abandon_prepared_local_http_sequential_run, prepared=prepared)
        # This slice observes preparation before the execution coordinator.
        return SimpleNamespace(
            state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            prepare_result=None,
            reason=None,
        )

    def prepare_standard(self):
        self.prepare_case()
        self.runner.invoke(
            claimed=self.claimed,
            goal_text_blocks=("Hello.",),
            artifact_blocks=(),
            conversation_history=AgentRunConversationHistorySource(messages=(), truncated=False),
            workspace=self.workspace,
            activity_sink=lambda *_: None,
        )
        self.assertIsNotNone(self.prepared_result)
        self.assertIs(
            self.prepared_result.state,
            SequentialRunInitialChallengePreparationState.PREPARED,
            self.prepared_result.reason,
        )
        prepared = self.prepared_result.prepared
        initial = prepared._approval_inputs()[1]
        self.assertEqual(
            initial.live_currentness._worker_settings_for_consumption(
                prepare_result=prepared.prepare_result, binding=initial.live_currentness.binding
            ).payload["settings"],
            {"max_moves": 3},
        )
        return prepared

    def save_settings(self, *, max_moves):
        plugin_id = self.standard.document.agent_provider_plugin_id
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            current = session.settings.get(plugin_id=plugin_id)
        return replace_plugin_settings(
            home=self.home,
            plugin_source_roots=self.roots,
            plugin_id=plugin_id,
            settings={"max_moves": max_moves},
            expected_revision=None if current is None else current.revision,
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def durable(self, prepared):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
            return session.sequential_challenges.get(
                prepared.prepare_result.challenge_packet.challenge_id
            )

    def approve(self, prepared):
        challenge = self.durable(prepared)
        proof = _proof(
            challenge=challenge,
            session=self.presenter,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        result = apply_verified_web_local_http_sequential_run_decision(
            prepared=prepared,
            challenge_packet=prepared.prepare_result.challenge_packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            presenter_proof=proof,
        )
        self.assertIs(result.state, SequentialRunApprovalDecisionResultState.APPROVED)
        return proof
