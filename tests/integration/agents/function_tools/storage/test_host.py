"""Real selected initial consent, worker callbacks, delivery and lifecycle freeze."""

import json
import os
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    _callbacks,
    _retire_host,
    _semantic,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.lifecycle import (
    read_function_tool_lifecycle_records,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.execution.typed_tools import (
    prepare_typed_tool_executor,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.capabilities.contract_declarations import CapabilityContractReference
from branespace.kernel.domain.extensions.plugin_views import PluginViewToolResultAccessDeclaration
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_PROPOSAL_REJECTED_EVENT
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.contract.extensions.catalogs.manifests import test_tool_result_views as views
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
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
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

    def test_sealing_and_acknowledgement_perform_no_database_operations(self):
        meter = PortableDriverCalls(root=Path.cwd())
        delivered = []
        deliver = FunctionToolWorkerHostSession.callback_delivery_window
        seal_base = FunctionToolWorkerHostSession.seal_base_blocks
        seal_transient = FunctionToolWorkerHostSession.seal_transient_blocks

        def seal(method, host, **values):
            with meter.measure("seal.request"):
                return method(host, **values)

        @contextmanager
        def window(host, *, operation, operation_ordinal):
            if operation not in {"seal_base", "seal_transient"}:
                with deliver(
                    host, operation=operation, operation_ordinal=operation_ordinal
                ) as current:
                    yield current
                return
            with (
                meter.measure("seal.acknowledgement"),
                deliver(host, operation=operation, operation_ordinal=operation_ordinal) as current,
            ):
                delivered.append((operation, current))
                yield current

        with (
            meter.enabled(),
            patch.object(
                FunctionToolWorkerHostSession,
                "seal_base_blocks",
                lambda host, **values: seal(seal_base, host, **values),
            ),
            patch.object(
                FunctionToolWorkerHostSession,
                "seal_transient_blocks",
                lambda host, **values: seal(seal_transient, host, **values),
            ),
            patch.object(FunctionToolWorkerHostSession, "callback_delivery_window", window),
        ):
            result = self.f.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(
            delivered, [("seal_base", True), ("seal_transient", True), ("seal_transient", True)]
        )
        self.assertEqual(meter.calls, [])
        self.assertEqual(len(self.f.source.requests()), 1)

    def test_sealing_cancelled_before_enqueue_remains_fenced(self):
        deliver = FunctionToolWorkerHostSession.callback_delivery_window
        delivered = []

        @contextmanager
        def cancel(host, *, operation, operation_ordinal):
            if operation == "seal_base":
                host.revoke_callbacks_for_cancellation()
            with deliver(host, operation=operation, operation_ordinal=operation_ordinal) as current:
                delivered.append((operation, current))
                yield current

        with patch.object(FunctionToolWorkerHostSession, "callback_delivery_window", cancel):
            result = self.f.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(delivered, [("seal_base", False)])
        self.assertEqual(self.f.source.requests(), [])

    def test_staging_uses_acknowledgements_without_a_readback_phase(self):
        from branespace.app.services.agents.runs.function_tools.execution import host_session

        with patch.object(
            host_session,
            "function_tool_lifecycle_readback",
            side_effect=AssertionError("Staging must use the acknowledged prefix."),
        ):
            result = self.f.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        self.assertEqual(len(self.f.source.requests()), 1)

    def test_revocation_after_staging_still_withholds_delivery(self):
        self._assert_revoked_delivery("tool_model_inference")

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

    def test_unavailable_delivery_read_is_not_a_grant_revocation(self):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            _FunctionToolCurrentnessReadUnavailable,
        )

        result = self._assert_delivery_failure(
            _FunctionToolCurrentnessReadUnavailable("fixture read"), "failed", RunState.FAILED
        )
        self.assertEqual(result.reason_code, "worker_failed")

    def test_unknown_delivery_transaction_cannot_become_known_failure(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self._assert_delivery_failure(
            TransactionCommitOutcomeUnknownError("fixture lost acknowledgement"),
            "outcome_unknown",
            RunState.RUNNING,
        )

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

    def test_initial_disclosure_rechecks_content_without_discarding_connection_facts(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        self.arrange_host()
        observed = self.enterContext(
            PreparationObservations(
                provider=self.provider,
                history=self.history,
                require_local=lambda: None,
            )
        )
        self.admission._prompt_observations = self.admission._history_observations = observed
        keys = {
            domain: ("initial_disclosure_fixture", domain)
            for domain in ("history", "catalog", "authorization")
        }
        with self.storage.observe_prompt(observed):
            with self.storage.read("fixture_disclosure_inputs") as phase:
                for domain, key in keys.items():
                    observed.read_in_session(
                        phase.session, key, lambda: "validated", dependency=domain
                    )
            retained = set(observed._prompt_answers)
            if self.requires_prompt_reuse:
                self.assertEqual(retained, set(keys.values()))
            self.admit_disclosure()
            self.assertNotIn(keys["history"], observed._prompt_answers)
            for domain in ("catalog", "authorization"):
                self.assertEqual(keys[domain] in observed._prompt_answers, keys[domain] in retained)
            observed.require_open()
        self.assertEqual(self.requests(), [])

    def test_actual_worker_host_delivers_and_freezes_one_model_move(self):
        self.arrange_host()
        result = self.execute_host()
        self.assertIsNotNone(result)
        frozen = self.host.freeze()
        (move,) = self.durable_moves()
        self.assertIs(move.state, MoveState.COMPLETED)
        self.assertEqual(tuple(record.move for record in frozen.records), (move,))
        self.assertEqual((frozen.callback_attempt_count, frozen.callback_return_count), (1, 1))
        self.assertFalse(frozen.outcome_unknown)
        self.assertFalse(frozen.poisoned)
        self.assertEqual(len(self.requests()), 1)
        self.assertGreater(self.host._delivered_frames, 0)
        self.assert_no_terminal_publication()

    def test_actual_worker_host_reviews_executes_and_freezes_model_tool_model(self):
        self.arrange_host()
        result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.text_outputs, (FINAL["assistant_text"],))
        frozen = self.host.freeze()
        self.assertEqual(
            [record.role.value for record in frozen.records],
            ["model_inference", "tool_invocation", "model_inference"],
        )
        self.assertEqual(tuple(record.move for record in frozen.records), self.durable_moves())
        self.assertFalse(frozen.outcome_unknown or frozen.poisoned)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.requests()), 2)
        self.assert_no_terminal_publication()

    def test_denied_tool_has_a_receipt_and_no_tool_move(self):
        self.arrange_host()
        self.execute_responses([self.tool_proposal(), FINAL], decision=False)
        frozen = self.host.freeze()
        self.assertEqual(
            [record.role.value for record in frozen.records], ["model_inference", "model_inference"]
        )
        self.assertEqual(
            [event.payload["diagnostic_code"] for event in self.receipts()], ["approval_denied"]
        )
        self.assertFalse(frozen.outcome_unknown or frozen.poisoned)
        self.assertEqual(len(self.displays), 1)

    def test_malformed_proposal_is_acknowledged_before_another_model_request(self):
        self.arrange_host()
        self.execute_responses(
            [
                {
                    "schema_version": 1,
                    "response_kind": "malformed_proposal",
                    "malformed_reason": "proposal_batch_unsupported",
                },
                FINAL,
            ]
        )
        frozen = self.host.freeze()
        self.assertEqual(len(frozen.records), 2)
        self.assertEqual(
            self.receipts()[0].payload["diagnostic_code"], "proposal_batch_unsupported"
        )
        self.assertFalse(frozen.outcome_unknown or frozen.poisoned)
        self.assertEqual(self.displays, [])

    def test_lost_model_acknowledgement_is_not_repaired_by_freeze(self):
        self.arrange_host()
        write, lost = RunStorage.write, []

        @contextmanager
        def uncertain(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if owner is self.storage and operation == "model_move_settle":
                lost.append(operation)
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with (
            patch.object(RunStorage, "write", uncertain),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute_host()
        self.assertEqual(lost, ["model_move_settle"])
        self.assertIs(self.durable_moves()[0].state, MoveState.COMPLETED)
        frozen = self.host.freeze()
        self.assertTrue(frozen.outcome_unknown)
        self.assertIs(frozen.records[0].move.state, MoveState.RUNNING)
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertEqual(len(self.requests()), 1)
        self.assert_no_terminal_publication()

    def test_freeze_refuses_a_different_journal_history(self):
        self.arrange_host()
        self.execute_host()
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with (
            patch.object(self.journal, "_history", foreign),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.host.freeze()
        self.assertIsNone(self.host._lifecycle_snapshot)

    def test_freeze_refuses_a_different_owner_even_on_the_same_store(self):
        self.arrange_host()
        self.execute_host()
        other = RunStorage(self.provider, self.history)
        self.addCleanup(other.close)
        with (
            patch.object(self.journal, "_storage", other),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.host.freeze()
        self.assertIsNone(self.host._lifecycle_snapshot)

    def test_lifecycle_readback_rejects_participant_replacement_after_prefix_read(self):
        self.arrange_host()
        self.execute_host()
        with self.provider.session(readonly=True) as other:
            foreign = other.tool_approvals
        read, replaced = RunStorage.read, []

        @contextmanager
        def changing(owner, operation):
            with read(owner, operation) as phase:
                session = phase.session
                original = session.runtime.list_moves_for_run

                def replace_after_read(run_id):
                    moves = original(run_id)
                    session.tool_approvals = foreign
                    replaced.append(run_id)
                    return moves

                with (
                    patch.object(session, "tool_approvals", session.tool_approvals),
                    patch.object(session.runtime, "list_moves_for_run", replace_after_read),
                ):
                    yield phase

        with patch.object(RunStorage, "read", changing), self.assertRaises(TransactionScopeError):
            read_function_tool_lifecycle_records(model=self.moves, journal=self.journal)
        self.assertEqual(replaced, [self.claim.run.id])
        self.assertIsNone(self.host._lifecycle_snapshot)
        self.assert_no_terminal_publication()

    def test_freeze_retains_acknowledgements_when_fresh_readback_is_unavailable(self):
        self.arrange_host()
        self.execute_host()
        with patch.object(RunStorage, "read", side_effect=RuntimeError("unavailable")) as read:
            frozen = self.host.freeze()
            read.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                read_function_tool_lifecycle_records(model=self.moves, journal=self.journal)
            read.assert_called_once()
        self.assertFalse(frozen.outcome_unknown)
        self.assertEqual(tuple(record.move for record in frozen.records), self.durable_moves())
        self.assert_no_terminal_publication()

    def test_lost_tool_acknowledgement_is_not_repaired_by_freeze(self):
        self.arrange_host()
        original, lost = self.journal._read_record, []

        def lose(invocation_id, *, phase=None):
            record = original(invocation_id, phase=phase)
            if record is not None and record.settlement is not None:
                lost.append(invocation_id)
                raise RuntimeError("synthetic lost tool acknowledgement")
            return record

        with (
            patch.object(self.journal, "_read_record", lose),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(len(lost), 1)
        moves = self.durable_moves()
        self.assertEqual(len(moves), 2)
        self.assertIs(moves[-1].state, MoveState.COMPLETED)
        frozen = self.host.freeze()
        self.assertTrue(frozen.outcome_unknown)
        self.assertIs(frozen.records[-1].move.state, MoveState.RUNNING)
        self.assertFalse(self.host.relevant_effect_outcomes_are_known())
        self.assertEqual(len(self.requests()), 1)
        self.assert_no_terminal_publication()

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

    def test_declared_result_view_receives_the_composed_provider(self):
        self.arrange_host()
        value = self.profile.record.document.function_tool_bindings.bindings[0].payload
        view = replace(
            views.parse(views.declaration()),
            tool_result_access=PluginViewToolResultAccessDeclaration(
                provider_id=value["provider_id"],
                capability_name=value["capability_name"],
                contract_reference=CapabilityContractReference(
                    value["contract_steward_plugin_id"],
                    value["contract_id"],
                    value["contract_digest"],
                ),
                response_field="presentation_json",
            ),
        )
        profile = replace(
            self.profile,
            _manifests=tuple(
                replace(plugin, manifest=replace(plugin.manifest, view_types=(view,)))
                if plugin.plugin_id == value["provider_plugin_id"]
                else plugin
                for plugin in self.profile._manifests
            ),
        )
        with (
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.typed_tools.ToolViewResultService"
            ) as capture,
        ):
            prepare_typed_tool_executor(
                resources=self.resources,
                profile=profile,
                journal=self.journal,
                custody=self.custody,
                vault=None,
            )
        self.assertIs(capture.call_args.kwargs["storage_provider"], self.provider)
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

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
