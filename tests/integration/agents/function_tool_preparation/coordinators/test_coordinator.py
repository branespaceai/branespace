"""Managed initial consent, real worker, CLI tool consent and canonical closure."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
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
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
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


def own_case(test, case):
    # Late registrations stay in the child's original cleanup slot. A nested
    # doCleanups() can return False without failing the running test.
    case.addCleanup = test.enterContext(ExitStack()).callback
    return case


def _assert_initialized(case):
    if case.initialized.custody is not None:
        case.addCleanup(case.initialized.custody.close)
    case.assertEqual(case.initialized.state.value, "initialized")


def _responses(prepared, arguments_json):
    tool = prepared.profile.record.document.function_tool_bindings.bindings[0]
    return [
        {
            "schema_version": 1,
            "response_kind": "tool_proposal",
            "proposal": {
                "tool_alias": tool.definition.payload["tool_alias"],
                "arguments_json": arguments_json,
            },
        },
        worker_fixture.FINAL,
    ]


def _inspect(home, run):
    return inspect_function_tool_run(
        storage_provider=sqlite_storage_provider(home), home=home, job_id=run.job_id
    )


def cli_service(test, home):
    service = AgentSessionService(app_home=home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",))
    test.addCleanup(service.close)
    return service


def cancel_cli_turn(service, turn, home):
    return service.cancel_turn(
        session_id=turn.conversation_id,
        turn_id=turn.turn_id,
        command_origin="local.cli",
        authority_scope=f"app_home:{home}",
        idempotency_key=str(uuid4()),
    )


def model_responses(harness, hosts, responses):
    original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

    def model(host, **values):
        if host not in hosts:
            hosts.append(host)
        harness.set_response(responses.pop(0))
        return original(host, **values)

    return patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model)


def cli_terminal(displays, decision, select):
    class Terminal:
        def present_and_select_exact(self, **values):
            displays.append(values["display_bytes"])
            return select(values)

        def present_and_confirm_prepared(self, **values):
            displays.append(values["display_bytes"])
            return decision

    @contextmanager
    def terminal():
        yield Terminal()

    return patch(
        "branespace.app.services.agents.runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
        side_effect=terminal,
    )


class FunctionToolWebCoordinatorTests(unittest.TestCase):
    def setUp(self, *, context_limit=65536):
        from tests.integration.agents.function_tool_preparation.initial_consent.test_owner import (
            FunctionToolWebInitialOwnerTests,
        )

        self.f = own_case(self, FunctionToolWebInitialOwnerTests())
        setup_context_worker(
            self.f, type(self.f).setUp, expand_tool_result=False, context_limit=context_limit
        )
        self.initialized = self.f.owner.decide_web_and_consume(**self.f.inputs())
        _assert_initialized(self)
        self.h = self.f.h
        self.turn = self.initialized.custody._turn
        self.responses = _responses(self.f.prepared, '{"message":"disposable Web argument"}')
        self.presenter = self.session = None
        self.hosts = []

    def execute(
        self, *, decision="approve", behavior=None, remember_scope=None, additional_decisions=()
    ):
        initial_requests = list(self.h.requests())
        attached = Event()

        def ready(*, presenter, session):
            self.assertEqual(self.h.requests(), initial_requests)
            self.assertNotEqual(session.presenter_session_id, self.f.session.presenter_session_id)
            self.assertEqual(session.shell_origin, self.f.session.shell_origin)
            self.presenter, self.session = presenter, session
            attached.set()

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
            model_responses(self.h, self.hosts, self.responses),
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

    def test_uncertain_web_mcp_effect_keeps_the_running_prefix_without_model_continuation(self):
        terminal, seen, _ = self.execute(
            behavior=lambda body, _: reply(body, {"isError": True, "content": []})
        )
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.h.requests()), 1)
        inspected = _inspect(self.h.home, terminal)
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


class FunctionToolCoordinatorTests(unittest.TestCase):
    def setUp(self, *, public_submission=None):
        self.f = own_case(self, fixture.FunctionToolInitialAuthorityTests())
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
        _assert_initialized(self)
        self.responses = _responses(self.f.prepared, '{"message":"disposable managed argument"}')
        self.hosts, self.displays = [], []

    def execute(self, *, decision=True, behavior=None, runner=execute_function_tool_cli_launch):
        def select(_values):
            return (
                ("once", "conversation", "profile", "deny").index(decision)
                if type(decision) is str
                else (0 if decision else 3)
            )

        behavior = behavior or (
            lambda body, _: reply(
                body, {"content": [{"type": "text", "text": "disposable managed result"}]}
            )
        )
        with (
            model_responses(self.f.owner.harness, self.hosts, self.responses),
            cli_terminal(self.displays, decision, select),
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
        inspection = _inspect(self.f.prepared.profile.home, result)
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

    def test_uncertain_remote_effect_keeps_the_actual_running_prefix_without_retry(self):
        result, seen = self.execute(
            behavior=lambda body, _: reply(body, {"isError": True, "content": []}),
            runner=execute_function_tool_cli_turn,
        )
        self.assertIs(result.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIsNone(result.output_message_id)
        self.assertEqual(len(seen), 1)
        inspection = _inspect(self.f.prepared.profile.home, result)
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

    def _new_service(self):
        return cli_service(self, self.f.prepared.profile.home)

    def publish(self, turn, result):
        service = self._new_service()
        return service.complete_sequential_turn(
            claimed=turn,
            generation_id=turn.claimed_generation_id,
            response_payload=result.response,
            agent_run_invocation_id=turn.agent_run_invocation_id,
        )
