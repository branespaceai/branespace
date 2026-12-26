"""Durable cancellation while the actual function-tool worker owns a turn."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution import cli_presenter
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as fixture,
)
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolCancellationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolCoordinatorTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.turn = self.f.initialized.custody._turn
        self.home = self.f.f.prepared.profile.home

    def cancel(self):
        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.addCleanup(service.close)
        return service.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )

    def _cancel_before(self, target, method):
        invoke = getattr(target, method)

        def cancelled(*args, **kwargs):
            self.cancel()
            return invoke(*args, **kwargs)

        return patch.object(target, method, cancelled)

    def _assert_withheld(self, terminal, state):
        self.assertIs(terminal.state, state)
        self.assertIsNone(terminal.output_message_id)

    def _assert_dispatched(self, terminal, seen, state):
        self._assert_withheld(terminal, state)
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.f.f.owner.harness.requests()), 1)

    def _record(self, classification=None):
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            job_id=self.turn.job_id,
        )
        if classification is not None:
            self.assertEqual(inspection["classification"], classification)
        return inspection["record"]

    def _before_review_record(self, terminal, seen):
        self._assert_withheld(terminal, AgentSessionTurnState.CANCELLED)
        self.assertEqual(seen, [])
        self.assertEqual(self.f.displays, [])
        record = self._record("cancelled")
        self.assertEqual(record["move_count"], 1)
        return record

    def test_cancel_before_tool_admission_closes_known_run_without_remote_effect(self):
        with self._cancel_before(FunctionToolWorkerHostSession, "invoke_bound_tool"):
            terminal, seen = self.f.execute(runner=execute_function_tool_cli_turn)
        record = self._before_review_record(terminal, seen)
        self.assertEqual(record["known_attempt_count"], 1)
        (receipt,) = record["receipts"]["items"]
        self.assertIsNone(receipt["move_id"])
        self.assertEqual(receipt["stage"], "proposal")
        self.assertEqual(receipt["effect_certainty"], "no_effect")
        self.assertEqual(receipt["reason_code"], "binding_drifted")
        self.assertEqual(record["delegation_state"], "closed")

    def test_cancel_after_dispatch_preserves_known_effect_without_delivering_result(self):
        def cancel_then_reply(body, _):
            self.cancel()
            return reply(body, {"content": [{"type": "text", "text": "disposable settled effect"}]})

        terminal, seen = self.f.execute(
            behavior=cancel_then_reply, runner=execute_function_tool_cli_turn
        )
        self._assert_dispatched(terminal, seen, AgentSessionTurnState.CANCELLED)
        record = self._record("cancelled")
        self.assertEqual(record["move_count"], 2)
        self.assertEqual(record["known_attempt_count"], 1)
        self.assertEqual(record["known_unsuccessful_count"], 0)

    def test_cancel_at_model_delivery_preserves_known_move_without_delivering_proposal(self):
        self._assert_model_delivery_cancellation("tool_model_inference")

    def _assert_model_delivery_cancellation(self, expected_operation):
        materialize = FunctionToolWorkerHostSession._materialize_model_frame
        delivered = []

        def cancelled(host, custody, ordinal, operation):
            self.assertEqual(operation, expected_operation)
            delivered.append(operation)
            self.cancel()
            return materialize(host, custody, ordinal, operation)

        with patch.object(FunctionToolWorkerHostSession, "_materialize_model_frame", cancelled):
            terminal, seen = self.f.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(delivered, [expected_operation])
        record = self._before_review_record(terminal, seen)
        self.assertEqual(record["known_attempt_count"], 0)

    def test_cancel_during_operation_review_records_refusal_without_dispatch(self):
        with self._cancel_before(cli_presenter, "_confirm_exact_cli_review"):
            terminal, seen = self.f.execute(runner=execute_function_tool_cli_turn)
        self._assert_withheld(terminal, AgentSessionTurnState.CANCELLED)
        self.assertEqual(len(self.f.displays), 1)
        self.assertEqual(seen, [])
        record = self._record("cancelled")
        self.assertEqual(record["move_count"], 1)
        self.assertEqual(record["known_attempt_count"], 1)
        self.assertEqual(record["known_unsuccessful_count"], 1)

    def test_unknown_dispatched_effect_remains_unknown_after_cancellation(self):
        def cancel_then_reply(body, _):
            self.cancel()
            return reply(body, {"isError": True, "content": []})

        with patch.object(
            FunctionToolWorkerHostSession,
            "revoke_callbacks_for_cancellation",
            autospec=True,
            side_effect=FunctionToolWorkerHostSession.revoke_callbacks_for_cancellation,
        ) as revoke:
            terminal, seen = self.f.execute(
                behavior=cancel_then_reply, runner=execute_function_tool_cli_turn
            )
        revoke.assert_called_once()
        self._assert_dispatched(terminal, seen, AgentSessionTurnState.OUTCOME_UNKNOWN)
        record = self._record("outcome_unknown")
        self.assertEqual(record["run_state"], "running")
        self.assertEqual(record["delegation_state"], "revoked")
        self.assertEqual(record["known_attempt_count"], 0)
        self.assertIsNotNone(record["quarantined_resource"])
        self.assertIsNone(self.f.initialized.custody._prepared)
        self.assertEqual(self.f.hosts[0]._execution_state().execution_phase, "finished")

    def test_unavailable_cancellation_read_preserves_unknown_dispatched_effect(self):
        read = FunctionToolRunCurrentness._turn_cancellation_requested
        missed = []

        def unavailable(live, *, storage_phase=None, row_read=None):
            if storage_phase is None:
                missed.append(True)
                raise FunctionToolSessionUnavailable("disposable cancellation read unavailable")
            return read(live, storage_phase=storage_phase, row_read=row_read)

        with patch.object(FunctionToolRunCurrentness, "_turn_cancellation_requested", unavailable):
            terminal, seen = self.f.execute(
                behavior=lambda body, _: reply(body, {"isError": True, "content": []}),
                runner=execute_function_tool_cli_turn,
            )
        self.assertEqual(missed, [True])
        self._assert_dispatched(terminal, seen, AgentSessionTurnState.OUTCOME_UNKNOWN)
        record = self._record()
        self.assertEqual(record["run_state"], "running")
        self.assertEqual(record["delegation_state"], "active")
        self.assertIsNotNone(record["quarantined_resource"])

    def test_revocation_readback_loss_does_not_claim_cancelled_or_retry(self):
        read = RunStorage.read
        cancelled = self._cancel_before(FunctionToolWorkerHostSession, "invoke_bound_tool")
        lost = []

        @contextmanager
        def lost_readback(storage, operation):
            with read(storage, operation) as phase:
                if operation != "cancellation.readback":
                    yield phase
                    return
                delegations = phase.session.sequential_delegations
                get = delegations.get

                def missing(delegation_id):
                    self.assertEqual(get(delegation_id).state.value, "revoked")
                    lost.append(delegation_id)
                    return None

                with patch.object(delegations, "get", missing):
                    yield phase

        with patch.object(RunStorage, "read", lost_readback), cancelled:
            terminal, seen = self.f.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(len(lost), 1)
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(seen, [])
        record = self._record("outcome_unknown")
        self.assertEqual(record["delegation_state"], "revoked")
        self.assertEqual(record["run_state"], "running")
        self.assertEqual(record["move_count"], 1)
        self.assertIsNone(record["quarantined_resource"])


class FunctionToolComposedModelCancellationTests(unittest.TestCase):
    def test_cancel_at_composed_model_delivery_withholds_settled_proposal(self):
        case = FunctionToolCancellationTests()
        self.addCleanup(case.doCleanups)
        source = fixture.worker_fixture.WORKER_SOURCE.replace(
            "context.invoke_bound_tool_model_inference(",
            "context.invoke_bound_composed_tool_model_inference(",
        )
        with patch.object(fixture.worker_fixture, "WORKER_SOURCE", source):
            case.setUp()
        invoke = FunctionToolWorkerHostSession.invoke_bound_composed_tool_model_inference

        def select_model(host, **values):
            case.f.hosts.append(host)
            case.f.f.owner.harness.set_response(case.f.responses.pop(0))
            return invoke(host, **values)

        with patch.object(
            FunctionToolWorkerHostSession,
            "invoke_bound_composed_tool_model_inference",
            select_model,
        ):
            case._assert_model_delivery_cancellation("tool_model_composed_inference")
