"""Managed initial consent, real worker, CLI tool consent and canonical closure."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime import (
    function_tool_execution as turn_execution,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    execute_function_tool_web_turn,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from tests.integration.agents.function_tool_approval.review import (
    test_remote_review as approval_fixture,
)
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolWebCoordinatorTests(unittest.TestCase):
    def setUp(self, *, context_limit=65536):
        from tests.integration.agents.function_tool_preparation.initial_consent.test_owner import (
            FunctionToolWebInitialOwnerTests,
        )

        self.f = FunctionToolWebInitialOwnerTests()
        self.addCleanup(self.f.doCleanups)
        setup_context_worker(
            self.f, type(self.f).setUp, expand_tool_result=False, context_limit=context_limit
        )
        self.initialized = self.f.owner.decide_web_and_consume(**self.f.inputs())
        self.assertEqual(self.initialized.state.value, "initialized")
        self.addCleanup(self.initialized.custody.close)
        self.h = self.f.h
        self.turn = self.initialized.custody._turn
        tool = self.f.prepared.profile.record.document.function_tool_bindings.bindings[0]
        self.responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": tool.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"disposable Web argument"}',
                },
            },
            worker_fixture.FINAL,
        ]
        self.presenter = self.session = None
        self.hosts = []

    def execute(
        self, *, decision="approve", behavior=None, remember_scope=None, additional_decisions=()
    ):
        initial_requests = list(self.h.requests())
        attached = Event()
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def ready(*, presenter, session):
            self.assertEqual(self.h.requests(), initial_requests)
            self.assertNotEqual(session.presenter_session_id, self.f.session.presenter_session_id)
            self.assertEqual(session.shell_origin, self.f.session.shell_origin)
            self.presenter, self.session = presenter, session
            attached.set()

        def model(host, **values):
            if host not in self.hosts:
                self.hosts.append(host)
            self.h.set_response(self.responses.pop(0))
            return original(host, **values)

        def browser():
            try:
                self.assertTrue(attached.wait(timeout=15))
                selectors = dict(
                    command_origin="local.http",
                    job_id=self.turn.job_id,
                    presenter_session_id=self.session.presenter_session_id,
                    shell_origin=self.session.shell_origin,
                )
                revision = 0
                for choice, scope in ((decision, remember_scope), *additional_decisions):
                    while True:
                        snapshot = self.presenter.wait_for_approval(
                            **selectors,
                            after_revision=revision,
                            wait_ms=30_000,
                        )
                        self.assertGreater(
                            snapshot.approval_revision, revision, "Expected a fresh tool review"
                        )
                        revision = snapshot.approval_revision
                        if snapshot.state == "pending":
                            break
                        self.assertNotEqual(snapshot.state, "closed")
                    signer = approval_fixture.RemoteToolOperationReviewTests()
                    signer.session = self.session
                    approval = snapshot.review.approval.payload
                    self.assertEqual(approval["job_id"], self.turn.job_id)
                    self.assertEqual(approval["run_id"], self.turn.run_id)
                    receipt = self.presenter.submit_decision(
                        **selectors,
                        run_id=approval["run_id"],
                        worker_generation=approval["worker_generation"],
                        approval_id=snapshot.approval_id,
                        approval_revision=snapshot.approval_revision,
                        proof=signer.proof(
                            snapshot.review,
                            decision=choice,
                            **(
                                {
                                    "schema_id": "agent.run.web_shell_tool_operation_presenter_proof.v2",
                                    "remember_scope": scope,
                                }
                                if scope is not None
                                else {}
                            ),
                        ),
                        idempotency_key=str(uuid4()),
                        wait_ms=30_000,
                    )
                    self.assertEqual(receipt.state, "approved" if choice == "approve" else "denied")
                return receipt
            except BaseException:
                if self.presenter is not None:
                    self.presenter.close()
                raise

        behavior = behavior or (
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "disposable Web result"}]}
            )
        )
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
                side_effect=AssertionError("Web Run attempted controlling-terminal approval"),
            ) as terminal,
            fault_server(self.f.f.f.http, behavior) as seen,
        ):
            response = pool.submit(browser)
            try:
                result = execute_function_tool_web_turn(
                    self.initialized.custody, presenter_ready=ready
                )
            finally:
                receipt = response.result(timeout=45)
            terminal.assert_not_called()
        return result, seen, receipt

    def test_web_consent_worker_tool_approval_and_mcp_publish_one_canonical_turn(self):
        terminal, seen, receipt = self.execute()
        self.assertIs(terminal.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(terminal.turn_id, self.turn.turn_id)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.h.requests()), 2)
        service = AgentSessionService(
            app_home=self.h.home, plugin_source_roots=self.f.prepared.profile.source_roots
        )
        self.addCleanup(service.close)
        self.assertEqual(
            service._turn_view(terminal).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["move_count"], 3)
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=terminal.job_id, presenter_session_id=self.session.presenter_session_id
            )
        )
        self.assertTrue(self.presenter._closed)
        self.assertIsNone(self.initialized.custody._prepared)
        self.assertNotIn(self.session.presenter_session_key, repr(self.h.requests()))
        self.assertNotIn(self.session.presenter_session_key, repr(self.h.events.list_events()))
        self.assertEqual(len(self.hosts), 1)
        self.assertIsNone(self.hosts[0]._original_input)
        self.assertFalse(self.hosts[0]._callbacks._custody._results)
        self.assertEqual(receipt.state, "approved")

    def test_web_tool_denial_returns_to_the_model_without_an_mcp_effect(self):
        terminal, seen, receipt = self.execute(decision="deny")
        self.assertIs(terminal.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.h.requests()), 2)
        self.assertEqual(receipt.state, "denied")
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["move_count"], 2)
        self.assertEqual(inspected["record"]["known_unsuccessful_count"], 1)
        self.assertTrue(inspected["record"]["completed_with_tool_limitations"])
        self.assertTrue(self.presenter._closed)

    def test_uncertain_web_mcp_effect_keeps_the_running_prefix_without_model_continuation(self):
        terminal, seen, _ = self.execute(
            behavior=lambda body, _: reply(body, {"isError": True, "content": []})
        )
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.h.requests()), 1)
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["classification"], "outcome_unknown")
        self.assertEqual(inspected["record"]["move_count"], 2)
        self.assertEqual(inspected["record"]["run_state"], "running")
        self.assertIsNotNone(inspected["record"]["unresolved_tool_intent"])
        self.assertEqual(inspected["record"]["known_attempt_count"], 0)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=terminal.job_id, presenter_session_id=self.session.presenter_session_id
            )
        )
        with self.assertRaises(RuntimeError):
            execute_function_tool_web_turn(
                self.initialized.custody, presenter_ready=lambda **_: None
            )
        self.assertEqual(len(self.h.requests()), 1)

    def test_failed_web_presenter_delivery_retires_the_child_without_launching_work(self):
        received = []

        def unavailable(*, presenter, session):
            received.append((presenter, session))
            raise RuntimeError("fixture_presenter_delivery_unavailable")

        terminal = execute_function_tool_web_turn(
            self.initialized.custody, presenter_ready=unavailable
        )
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(received), 1)
        presenter, session = received[0]
        self.assertTrue(presenter._closed)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=terminal.job_id, presenter_session_id=session.presenter_session_id
            )
        )
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())
        self.assertIsNone(self.initialized.custody._prepared)
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["record"]["move_count"], 0)
        self.assertEqual(inspected["record"]["run_state"], "running")
        self.assertIsNone(terminal.output_message_id)


class FunctionToolCoordinatorTests(unittest.TestCase):
    def setUp(self, *, public_submission=None):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        if public_submission is None:
            setup_context_worker(
                self.f,
                lambda case: case.setUp(public_submission=True),
                expand_tool_result=False,
                context_limit=65536,
            )
        else:
            # Callers that supply their own providers choose the submission path.
            with patch.object(model_fixture, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
                self.f.setUp(public_submission=public_submission)
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(self.owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            self.initialized = self.owner.present_and_consume()
        self.assertEqual(self.initialized.state.value, "initialized")
        self.addCleanup(self.initialized.custody.close)
        tool = self.f.prepared.profile.record.document.function_tool_bindings.bindings[0]
        self.responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": tool.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"disposable managed argument"}',
                },
            },
            worker_fixture.FINAL,
        ]
        self.hosts, self.displays = [], []

    def execute(self, *, decision=True, behavior=None, runner=execute_function_tool_cli_launch):
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        harness, responses, hosts, displays = (
            self.f.owner.harness,
            self.responses,
            self.hosts,
            self.displays,
        )

        def model(host, **values):
            if host not in hosts:
                hosts.append(host)
            harness.set_response(responses.pop(0))
            return original(host, **values)

        class Terminal:
            def present_and_select_exact(self, **values):
                displays.append(values["display_bytes"])
                return (
                    ("once", "conversation", "profile", "deny").index(decision)
                    if type(decision) is str
                    else (0 if decision else 3)
                )

            def present_and_confirm_prepared(self, **values):
                displays.append(values["display_bytes"])
                return decision

        @contextmanager
        def terminal():
            yield Terminal()

        behavior = behavior or (
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "disposable managed result"}]}
            )
        )
        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
                side_effect=terminal,
            ),
            fault_server(self.f.owner.http, behavior) as seen,
        ):
            result = runner(self.initialized.custody)
        return result, seen

    def test_consumed_turn_runs_three_real_moves_and_releases_output_after_closure(self):
        with ThreadPoolExecutor(max_workers=1) as pool, self.assertRaises(RuntimeError):
            pool.submit(execute_function_tool_cli_launch, self.initialized.custody).result()
        self.assertIs(self.initialized.custody._prepared, self.f.prepared)
        self.assertFalse(self.initialized.custody._claimed)
        result, seen = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(result.response["move_count"], 3)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["turn_id"], self.f.turn.turn_id)
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)
        self.assertEqual(inspection["record"]["job_state"], "completed")
        self.assertEqual(inspection["record"]["run_state"], "completed")
        self.assertIsNone(self.initialized.custody._turn)
        self.assertIsNone(self.initialized.custody._prepared)
        self.assertEqual(len(self.hosts), 1)
        self.assertEqual(self.hosts[0]._execution_state().execution_phase, "finished")
        self.assertIsNone(self.hosts[0]._original_input)
        self.assertFalse(self.hosts[0]._callbacks._custody._results)
        with self.assertRaisesRegex(RuntimeError, "^function_tool_coordinator_unavailable$"):
            execute_function_tool_cli_launch(self.initialized.custody)

    def test_denial_returns_to_model_and_closes_without_a_tool_move(self):
        result, seen = self.execute(decision=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(seen, [])
        self.assertEqual(len(self.displays), 1)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["move_count"], 2)
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)
        self.assertEqual(inspection["record"]["known_unsuccessful_count"], 1)
        self.assertTrue(inspection["record"]["completed_with_tool_limitations"])

    def test_invalid_model_result_closes_the_actual_failed_move_without_output(self):
        self.responses = [worker_fixture.FINAL | {"unexpected": "disposable invalid output"}]
        result, seen = self.execute(runner=execute_function_tool_cli_turn)
        self.assertIs(result.state, AgentSessionTurnState.FAILED)
        self.assertIsNone(result.output_message_id)
        self.assertEqual(seen, [])
        self.assertEqual(self.displays, [])
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["classification"], "failed")
        self.assertEqual(inspection["record"]["move_count"], 1)
        self.assertEqual(inspection["record"]["run_state"], "failed")
        self.assertEqual(inspection["record"]["turn_state"], "failed")
        self.assertEqual(result.move_id, inspection["record"]["moves"]["items"][-1]["move_id"])
        self.assertEqual(self.hosts[0]._execution_state().execution_phase, "finished")

    def test_uncertain_remote_effect_keeps_the_actual_running_prefix_without_retry(self):
        result, seen = self.execute(
            behavior=lambda body, _: reply(body, {"isError": True, "content": []}),
            runner=execute_function_tool_cli_turn,
        )
        self.assertIs(result.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(result.output_message_id)
        self.assertEqual(len(seen), 1)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["classification"], "outcome_unknown")
        self.assertEqual(inspection["record"]["move_count"], 2)
        self.assertEqual(inspection["record"]["run_state"], "running")
        self.assertIsNotNone(inspection["record"]["unresolved_tool_intent"])
        self.assertEqual(inspection["record"]["known_attempt_count"], 0)
        self.assertEqual(inspection["record"]["turn_state"], "outcome_unknown")
        self.assertEqual(result.move_id, inspection["record"]["active_move_id"])
        self.assertIsNotNone(inspection["record"]["quarantined_resource"])
        self.assertEqual(len(self.f.owner.harness.requests()), 1)
        self.assertIsNone(self.initialized.custody._prepared)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_launch(self.initialized.custody)
        self.assertEqual(len(seen), 1)

    def test_revoked_leaf_after_consent_retires_launch_without_a_move_or_effect(self):
        owner = self.f.owner
        inspection = owner.grants.inspect()
        leaf = next(value for value in inspection.requirements if value.role == "leaf_effect")
        owner.grants.revoke(
            requirement_id=leaf.requirement_id,
            expected_preset_revision=inspection.preset_revision,
            expected_grant_revision=leaf.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        result, seen = self.execute()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.response)
        self.assertEqual(seen, [])
        self.assertEqual(self.hosts, [])
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(owner.harness.requests(), [])
        self.assertIsNone(self.initialized.custody._prepared)

    def publish(self, turn, result):
        service = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(service.close)
        return service.complete_sequential_turn(
            claimed=turn,
            generation_id=turn.claimed_generation_id,
            response_payload=result.response,
            agent_run_invocation_id=turn.agent_run_invocation_id,
        )

    def test_completed_run_publishes_its_object_backed_answer_and_turn_graph(self):
        with patch.object(
            FunctionToolWorkerHostSession, "terminal_cancellation_requested"
        ) as check:
            completed, _ = self.execute(runner=execute_function_tool_cli_turn)
        check.assert_not_called()
        self.assertIs(completed.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(completed.revision, 4)
        self.assertIsNotNone(completed.output_message_id)
        service = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(service.close)
        self.assertEqual(
            service._turn_view(completed).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=completed.job_id,
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["turn_state"], "completed")
        self.assertEqual(inspection["record"]["turn_terminal_event_id"], completed.latest_event_id)

    def test_cancellation_after_run_closure_withholds_output_and_preserves_known_run(self):
        turn = self.initialized.custody._turn
        result, _ = self.execute()
        self.assertEqual(result.state, "succeeded")
        service = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(service.close)
        service.cancel_turn(
            session_id=turn.conversation_id,
            turn_id=turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.f.prepared.profile.home}",
            idempotency_key=str(uuid4()),
        )
        cancelled = self.publish(turn, result)
        self.assertIs(cancelled.state, AgentSessionTurnState.CANCELLED)
        self.assertIsNone(cancelled.output_message_id)
        self.assertEqual(cancelled.revision, 5)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["turn_state"], "cancelled")
        self.assertEqual(inspection["record"]["run_state"], "completed")
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)

    def test_publication_acknowledgement_loss_reads_back_without_republishing(self):
        complete = AgentSessionService.complete_sequential_turn

        def lost(service, **values):
            complete(service, **values)
            raise AgentSessionOutcomeUnknown("disposable publication acknowledgement loss")

        with patch.object(
            AgentSessionService, "complete_sequential_turn", autospec=True, side_effect=lost
        ) as publish:
            terminal, seen = self.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(publish.call_count, 1)
        self.assertIs(terminal.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(terminal.revision, 4)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.f.owner.harness.requests()), 2)

    def test_missing_run_readback_preserves_binding_without_inventing_a_tail(self):
        inspect = turn_execution._inspect_bound_run
        inspected = 0

        def missing_once(home, claimed, **storage):
            nonlocal inspected
            inspected += 1
            return None if inspected == 1 else inspect(home, claimed, **storage)

        with patch.object(turn_execution, "_inspect_bound_run", side_effect=missing_once):
            terminal, seen = self.execute(
                behavior=lambda body, _: reply(body, {"isError": True, "content": []}),
                runner=execute_function_tool_cli_turn,
            )
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(terminal.move_id)
        self.assertEqual(len(seen), 1)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspection["classification"], "outcome_unknown")
        self.assertEqual(inspection["record"]["move_count"], 2)
        self.assertIsNotNone(inspection["record"]["active_move_id"])
        self.assertIsNotNone(inspection["record"]["quarantined_resource"])
        self.assertIsNone(terminal.output_message_id)

    def test_terminal_readback_loss_releases_no_answer_or_reexecution(self):
        turn = self.initialized.custody._turn
        complete = AgentSessionService.complete_sequential_turn
        committed = []

        def lost_reply(service, **values):
            terminal = complete(service, **values)
            committed.append(terminal.latest_event_id)
            raise AgentSessionOutcomeUnknown("disposable publication acknowledgement loss")

        with (
            patch.object(AgentSessionService, "complete_sequential_turn", lost_reply),
            patch.object(turn_execution, "inspect_function_tool_run", return_value=None),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.execute(runner=execute_function_tool_cli_turn)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=turn.job_id,
        )
        self.assertEqual(committed, [inspection["record"]["turn_terminal_event_id"]])
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["turn_state"], "completed")
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)
        self.assertEqual(len(self.f.owner.harness.requests()), 2)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(self.initialized.custody)

    def test_publication_failure_keeps_completed_run_known_and_withholds_output(self):
        with patch.object(
            AgentSessionService,
            "complete_sequential_turn",
            side_effect=AgentSessionUnavailable("disposable pre-publication failure"),
        ) as publish:
            terminal, seen = self.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(publish.call_count, 1)
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(seen), 1)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.prepared.profile.home),
            home=self.f.prepared.profile.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["run_state"], "completed")
        self.assertEqual(inspection["record"]["turn_state"], "outcome_unknown")
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)
