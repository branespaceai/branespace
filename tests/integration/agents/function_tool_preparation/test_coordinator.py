"""Managed initial consent, real worker, CLI tool consent and canonical closure."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.function_tools.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agent_runs.function_tools.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agent_runs.function_tools.initial_owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agent_runs.function_tools.inspection import inspect_function_tool_run
from branespace.app.services.agent_sessions import function_tool_execution as turn_execution
from branespace.app.services.agent_sessions.commands import (
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.agent_sessions.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.session_turns import AgentSessionTurnState
from tests.integration.agents.function_tool_approval import test_remote_worker as worker_fixture
from tests.integration.agents.function_tool_preparation import test_initial_authority as fixture
from tests.integration.agents.function_tools import test_model_moves as model_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply
from tools.repository_paths import REPOSITORY_ROOT


class FunctionToolCoordinatorTests(unittest.TestCase):
    def setUp(self, *, public_submission=False):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        with patch.object(model_fixture, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
            self.f.setUp(public_submission=public_submission)
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(self.owner.close)
        with patch(
            "branespace.app.services.agent_runs.function_tools.initial_owner.LocalSequentialRunInitialChallengePresenter.present",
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
                "branespace.app.services.agent_runs.function_tools.cli_presenter.open_local_computer_execution_controlling_terminal",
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
            home=self.f.prepared.profile.home, job_id=result.job_id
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
            home=self.f.prepared.profile.home, job_id=result.job_id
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
            home=self.f.prepared.profile.home, job_id=result.job_id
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
            home=self.f.prepared.profile.home, job_id=result.job_id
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
            home=self.f.prepared.profile.home, job_id=result.job_id
        )
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(owner.harness.requests(), [])
        self.assertIsNone(self.initialized.custody._prepared)

    def publish(self, turn, result):
        service = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        return service.complete_sequential_turn(
            claimed=turn,
            generation_id=turn.claimed_generation_id,
            response_payload=result.response,
            agent_run_invocation_id=turn.agent_run_invocation_id,
        )

    def test_completed_run_publishes_its_object_backed_answer_and_turn_graph(self):
        completed, _ = self.execute(runner=execute_function_tool_cli_turn)
        self.assertIs(completed.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(completed.revision, 4)
        self.assertIsNotNone(completed.output_message_id)
        service = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.assertEqual(
            service._turn_view(completed).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        inspection = inspect_function_tool_run(
            home=self.f.prepared.profile.home, job_id=completed.job_id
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
            home=self.f.prepared.profile.home, job_id=result.job_id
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

        def missing_once(home, claimed):
            nonlocal inspected
            inspected += 1
            return None if inspected == 1 else inspect(home, claimed)

        with patch.object(turn_execution, "_inspect_bound_run", side_effect=missing_once):
            terminal, seen = self.execute(
                behavior=lambda body, _: reply(body, {"isError": True, "content": []}),
                runner=execute_function_tool_cli_turn,
            )
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(terminal.move_id)
        self.assertEqual(len(seen), 1)
        inspection = inspect_function_tool_run(
            home=self.f.prepared.profile.home, job_id=terminal.job_id
        )
        self.assertEqual(inspection["classification"], "outcome_unknown")
        self.assertEqual(inspection["record"]["move_count"], 2)
        self.assertIsNotNone(inspection["record"]["active_move_id"])
        self.assertIsNotNone(inspection["record"]["quarantined_resource"])
        self.assertIsNone(terminal.output_message_id)

    def test_terminal_readback_loss_releases_no_answer_or_reexecution(self):
        turn = self.initialized.custody._turn
        with (
            patch.object(turn_execution, "inspect_function_tool_run", return_value=None),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.execute(runner=execute_function_tool_cli_turn)
        inspection = inspect_function_tool_run(
            home=self.f.prepared.profile.home, job_id=turn.job_id
        )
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
            home=self.f.prepared.profile.home, job_id=terminal.job_id
        )
        self.assertEqual(inspection["classification"], "completed")
        self.assertEqual(inspection["record"]["run_state"], "completed")
        self.assertEqual(inspection["record"]["turn_state"], "outcome_unknown")
        self.assertEqual(inspection["record"]["known_attempt_count"], 1)
