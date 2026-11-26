"""Actual live source/resource/worker currentness with fixture initial consent."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.durable import (
    _inspect_lifecycle_durable_currentness,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as fixture
from tests.integration.agents.function_tools.execution.test_session_authority import (
    initialize_session,
)

_joined_lifecycle = SelectedFunctionToolCurrentness.lifecycle
_exact_turn_claim = FunctionToolRunCurrentness._read_turn_claim


def standalone_turn_claim(self, **options):
    """Legacy standalone fixture Runs; native consumer tests retain full turn joins."""
    phase = options["phase"]
    self._selected.storage.require_phase(phase)
    rows = phase.session.function_tool_turns.for_run(job_id=self._job.id, run_id=self._run.id)
    return None if rows is None else _exact_turn_claim(self, **options)


def standalone_lifecycle(
    selected, live, *, phase, scope, job, run, delegation, storage_phase, row_read=None
):
    """A standalone worker fixture has durable parents but no conversation turn to join."""
    if live._turn is not None:
        return _joined_lifecycle(
            selected,
            live,
            phase=phase,
            scope=scope,
            job=job,
            run=run,
            delegation=delegation,
            storage_phase=storage_phase,
            row_read=row_read,
        )
    selected.require(storage_phase, scope)
    if row_read is not None or storage_phase.session.function_tool_turns.for_run(
        job_id=job.id, run_id=run.id
    ):
        raise AssertionError("Standalone fixture unexpectedly has a conversation turn")
    return _inspect_lifecycle_durable_currentness(
        lineage=live._lineage,
        storage_provider=selected.storage.provider,
        expected_history=selected.history,
        storage_phase=storage_phase,
        captured_job=live._job,
        captured_run=live._run,
        captured_delegation=live._delegation,
        binding=live._binding,
        authority_scope=live._authority,
        phase=phase,
        job=job,
        run=run,
        delegation=delegation,
    ), None


class FunctionToolLiveCurrentnessTests(unittest.TestCase):
    def setUp(self, *, maximum_calls=32):
        self.f = fixture.RemoteFunctionToolWorkerTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp(
            session_initializer=lambda **values: initialize_session(
                **values, now=datetime.now(UTC).replace(microsecond=0)
            ),
            currentness_initializer=self.currentness,
            maximum_calls=maximum_calls,
        )

    def currentness(self, h, profile, computer, worker, session_id):
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=h.home,
            plugin_source_roots=(h.root,),
            mounted_runtime=h.mounted,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=h.claim.binding,
            authority_scope=h.claim.authority_scope,
        )
        self.enterContext(
            patch.object(FunctionToolRunCurrentness, "_read_turn_claim", standalone_turn_claim)
        )
        self.enterContext(
            patch.object(SelectedFunctionToolCurrentness, "lifecycle", standalone_lifecycle)
        )
        with h.run_storage.read("test.run.initialize") as phase:
            self.live = FunctionToolRunCurrentness(
                phase=phase,
                profile=profile,
                claim=h.claim,
                computer_proof=proof,
                worker=worker,
                session_id=session_id,
                storage=h.run_storage,
                expected_history=h.history,
            )
        self.addCleanup(self.live.close)
        return self.live

    def test_actual_live_boundary_allows_one_consented_worker_tool_round_trip(self):
        self.f.test_real_worker_approves_executes_and_continues_without_raw_result()
        with (
            self.f.h.run_storage.write("fixture_closed_boundary") as phase,
            self.assertRaises(FunctionToolSessionUnavailable),
        ):
            self.live.read_current_boundary(phase.scope, (), phase=phase)

    def test_worker_must_enter_exact_semantic_session_before_model_move_admission(self):
        h = self.f.h
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            h.invoke()
        self.assertEqual(h.store.list_moves_for_run(h.run.id), ())
        self.assertEqual(h.requests(), [])

    def test_catalog_custody_loss_after_denial_still_allows_model_continuation(self):
        original = self.f.envelope.invoke_bound_tool

        def invoke(**values):
            result = original(**values)
            self.f.base.base.catalog.close()
            return result

        with patch.object(self.f.envelope, "invoke_bound_tool", side_effect=invoke):
            self.f.test_denial_disables_exact_tool_and_worker_finishes_without_tool_moves()

    def test_context_grant_revocation_blocks_model_before_any_move(self):
        h = self.f.h
        authority = h.admission.context_egress_scope
        with h.run_storage.write("fixture_revoke") as phase:
            service = ScopedPermissionGrantService(
                grants=phase.session.scoped_permissions,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            service.revoke_in_current_transaction(
                scope=phase.scope,
                caller_plugin_id=h.identity.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="local.node.operator",
            )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.f.envelope)
        self.assertEqual(h.store.list_moves_for_run(h.run.id), ())
        self.assertEqual(h.requests(), [])
        self.assertEqual(self.f.callbacks.failure_kind, "model_callback_failed")

    def test_uncertain_effect_preserves_canonical_run_and_tool_move(self):
        self.f.test_uncertain_remote_effect_stops_worker_and_preserves_running_move()

    def test_revocation_after_model_settlement_prevents_worker_frame_delivery(self):
        h = self.f.h
        original = self.live.require_frame_delivery_currentness
        authority = h.admission.context_egress_scope

        def deliver(moves):
            with h.run_storage.write("fixture_revoke_delivery") as phase:
                service = ScopedPermissionGrantService(
                    grants=phase.session.scoped_permissions,
                    events=phase.session.events,
                    transactions=phase.session.transactions,
                )
                service.revoke_in_current_transaction(
                    scope=phase.scope,
                    caller_plugin_id=h.identity.agent_provider_plugin_id,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id="local.node.operator",
                )
            return original(moves)

        with (
            patch.object(self.live, "require_frame_delivery_currentness", side_effect=deliver),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.f.envelope)
        self.assertEqual(self.f.envelope.frames, [])
        self.assertEqual(len(h.store.list_moves_for_run(h.run.id)), 1)
        self.assertEqual(len(h.requests()), 1)
