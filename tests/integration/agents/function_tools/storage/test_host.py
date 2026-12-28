"""Real selected initial consent, worker callbacks, delivery and lifecycle freeze."""

import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    _callbacks,
    _retire_host,
    _semantic,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_PROPOSAL_REJECTED_EVENT
from tests.integration.agents.function_tool_approval.review import test_cli_review as cli_review
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import (
    test_live_owner as initial,
)
from tests.integration.agents.function_tool_preparation.storage import (
    test_profile,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SQLiteCallbackDeliveryTests(unittest.TestCase):
    def setUp(self):
        from tests.integration.agents.function_tool_approval.worker import test_remote_worker
        from tests.integration.agents.function_tools.storage.test_launch import SQLiteLaunchTests

        self.f = SQLiteLaunchTests(
            "test_skill_catalog_and_read_have_selected_content_free_provenance"
            if "skill" in self._testMethodName
            else "test_public_launch_returns_only_a_committed_selected_run"
        )
        self.addCleanup(self.f.doCleanups)
        source = test_remote_worker.WORKER_SOURCE
        if "sealing" in self._testMethodName:
            source = source.replace(
                "    base = context.seal_base_blocks(tuple(request['goal']))",
                "    base = context.seal_base_blocks(tuple(request['goal']))\n"
                "    context.seal_transient_blocks(({'type': 'text', 'text': 'first'},))\n"
                "    context.seal_transient_blocks(({'type': 'text', 'text': 'second'},))",
            )
        with patch.object(test_remote_worker, "WORKER_SOURCE", source):
            self.f.setUp()

    def test_skill_delivery_before_first_move_observes_revocation(self):
        self._assert_revoked_delivery("skill_catalog")

    def _assert_revoked_delivery(self, target):
        from contextlib import contextmanager

        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        deliver = FunctionToolWorkerHostSession.callback_delivery_window
        refused = []

        @contextmanager
        def revoke(host, *, operation, operation_ordinal):
            if operation == target:
                self.assertIsNotNone(host._pending_frame)
                if target == "skill_catalog":
                    self.assertEqual(host._pending_frame[2], ())
                else:
                    self.assertIsNotNone(host._callbacks._model_result)
                model = host._callbacks._model
                authority = model._bound.admission.context_egress_scope
                with host._currentness._storage.provider.session() as writer:
                    revoked = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer,
                    ).revoke(
                        caller_plugin_id=model._bound.identity.agent_provider_plugin_id,
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="local.node.operator",
                    )
                self.assertTrue(revoked.grant_found)
            with deliver(host, operation=operation, operation_ordinal=operation_ordinal) as current:
                if not current:
                    refused.append(operation)
                yield current

        with (
            patch.object(FunctionToolWorkerHostSession, "callback_delivery_window", revoke),
            patch.object(FunctionToolWorkerHostSession, "_materialize_model_frame") as materialize,
        ):
            result = self.f.launch()
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertEqual(result.reason_code, "binding_or_authority_changed")
        self.assertEqual(refused, [target])
        materialize.assert_not_called()
        self.assertEqual(len(self.f.source.requests()), int(target != "skill_catalog"))
        with self.f.reopen().session(readonly=True) as reader, reader.read_snapshot():
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.FAILED)
        if target == "skill_catalog":
            self.assertEqual(moves, ())
        else:
            (move,) = moves
            self.assertIs(move.state, MoveState.COMPLETED)

    def test_unconfirmed_delivery_cleanup_stops_without_replay(self):
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        self._assert_delivery_failure(
            TransactionCommittedCleanupError("fixture unconfirmed cleanup"),
            "outcome_unknown",
            RunState.RUNNING,
        )

    def _assert_delivery_failure(self, error, expected_result, expected_run):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        with (
            patch.object(
                FunctionToolRunCurrentness, "require_frame_delivery_currentness", side_effect=error
            ) as observe,
            patch.object(FunctionToolWorkerHostSession, "_materialize_model_frame") as materialize,
        ):
            result = self.f.launch()
        observe.assert_called_once()
        materialize.assert_not_called()
        self.assertEqual(len(self.f.source.requests()), 1)
        with self.f.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (move,) = reader.runtime.list_moves_for_run(result.run_id)
            self.assertIs(move.state, MoveState.COMPLETED)
            self.assertIs(reader.runtime.get_run(result.run_id).state, expected_run)
        self.assertEqual(result.state, expected_result, result.reason_code)
        return result

    def test_unacknowledged_move_cannot_be_adopted_by_delivery_readback(self):
        from branespace.app.services.agents.tools.execution.model_moves import (
            FunctionToolModelMoves,
        )

        settle = FunctionToolModelMoves._settle

        def lose_acknowledgement(model, *args, **kwargs):
            result = settle(model, *args, **kwargs)
            model._records.clear()
            return result

        with (
            patch.object(FunctionToolModelMoves, "_settle", lose_acknowledgement),
            patch.object(FunctionToolWorkerHostSession, "_materialize_model_frame") as materialize,
        ):
            result = self.f.launch()
        self.assertEqual(result.state, "outcome_unknown")
        materialize.assert_not_called()
        self.assertEqual(len(self.f.source.requests()), 1)
        with self.f.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (move,) = reader.runtime.list_moves_for_run(result.run_id)
        self.assertIs(move.state, MoveState.COMPLETED)


class SelectedHostFixture(SelectedWorkerFixture):
    terminal = cli_review.FunctionToolCliReviewTests.terminal

    def setup_worker(self, setup):
        from tests.integration.agents.function_tools.storage.test_launch import (
            SelectedLaunchContract,
        )

        return SelectedLaunchContract.setup_worker(self, setup)

    def arrange_host(self):
        owner = self.prepare_owner()
        with patch(initial._PRESENTER, return_value=True):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.prepared, _, self.claim, self.computer_plan = result.custody._claim_for_worker_launch()
        self.profile = self.prepared.profile
        self.request = AgentRunRequest.from_sequential_payload(
            self.prepared.prepare_result.plan.payload["request"]
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.storage.close)
        self.prepare_worker_session()
        self.resources = self.enterContext(ExitStack())
        self.outer, self.callbacks, self.custody, _, self.admit_disclosure = _callbacks(
            self.resources,
            self.prepared,
            self.claim,
            self.worker,
            storage=self.storage,
            history=self.history,
            computer_proof=self.live_arguments["computer_proof"],
            memory=None,
            session_id=self.session_id,
            expected_turn=result.custody._turn,
            vault=default_secret_vault_registry(),
            presenter_ready=None,
            delegations={},
        )
        self.moves = self.callbacks._model
        self.journal = self.callbacks._executor._journal
        self.admission = self.moves._bound.admission
        self.host = FunctionToolWorkerHostSession(
            currentness=self.outer,
            callbacks=self.callbacks,
            original_input=self.request.text_goals,
        )
        self.resources.callback(_retire_host, self.host, self.worker)
        self.control = self.source.control
        self.displays = []

    def execute_host(self):
        semantic = _semantic(
            self.prepared,
            self.claim,
            self.computer_plan,
            self.request,
            self.custody,
            self.session_id,
        )
        self.host.mark_worker_execution_started()
        try:
            return self.worker.execute(
                semantic_input=semantic,
                host_callbacks=self.host,
                before_disclosure=self.admit_disclosure,
            )
        finally:
            self.worker.terminate()
            self.host.freeze_callbacks()
            self.host.mark_worker_execution_returned()

    def tool_proposal(self):
        return {
            "schema_version": 1,
            "response_kind": "tool_proposal",
            "proposal": {
                "tool_alias": self.custody.worker_definitions()[0].definition.payload["tool_alias"],
                "arguments_json": '{"document_id":"approved-document"}',
            },
        }

    def execute_responses(self, responses, *, decision=True):
        original = self.host.invoke_bound_tool_model_inference
        pending = list(responses)

        def model(**values):
            self.control.write_text(json.dumps(pending.pop(0)))
            return original(**values)

        with (
            patch.object(self.host, "invoke_bound_tool_model_inference", model),
            self.terminal(decision),
        ):
            return self.execute_host()

    def assert_no_terminal_publication(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(self.claim.run.id).state.value, "running")
            self.assertEqual(reader.runtime.get_job(self.claim.job.id).state.value, "running")

    def receipts(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.events.list_events_by_type(event_types=(TOOL_PROPOSAL_REJECTED_EVENT,))


class SelectedHostContract(SelectedHostFixture):
    requires_prompt_reuse = False

    def test_lost_refusal_acknowledgement_withholds_frame_and_stops_new_calls(self):
        self.arrange_host()
        with (
            patch.object(
                self.callbacks._rejections, "_readback", side_effect=RuntimeError("lost receipt")
            ),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute_responses([self.tool_proposal(), FINAL], decision=False)
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(len(self.durable_moves()), 1)
        self.assertEqual(len(self.requests()), 1)
        frozen = self.host.freeze()
        self.assertTrue(frozen.poisoned and frozen.outcome_unknown)
        self.assert_no_terminal_publication()

    def test_no_declared_result_view_does_not_compose_a_capture_owner(self):
        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.typed_tools.ToolViewResultService",
            side_effect=AssertionError("unselected view owner"),
        ) as capture:
            self.arrange_host()
            self.execute_responses([self.tool_proposal(), FINAL])
        capture.assert_not_called()
        self.assertFalse(self.host.freeze().outcome_unknown)


class SQLiteHostTests(SelectedHostContract, unittest.TestCase):
    requires_prompt_reuse = True

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLHostTests(SelectedHostContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class MySQLHostTests(_NativeFactsFixture, SelectedHostContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleHostTests(_NativeFactsFixture, SelectedHostContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerHostTests(_NativeFactsFixture, SelectedHostContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
