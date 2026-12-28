"""Actual live source/resource/worker currentness with fixture initial consent."""

from __future__ import annotations

import unittest
from contextlib import ExitStack
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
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


def revoke_context_grant(h, authority):
    # Revocation is an independent write, outside the worker's observed Run phase.
    with h.run_storage.provider.session() as session:
        return ScopedPermissionGrantService(
            grants=session.scoped_permissions,
            events=session.events,
            transactions=session.transactions,
        ).revoke(
            caller_plugin_id=h.identity.agent_provider_plugin_id,
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=authority.schema_id,
            authority_scope_digest=authority.digest,
            actor_id="local.node.operator",
        )


class FunctionToolLiveCurrentnessTests(unittest.TestCase):
    def setUp(self, *, maximum_calls=32):
        self.f = fixture.RemoteFunctionToolWorkerTests()
        self.f.addCleanup = self.enterContext(ExitStack()).callback
        self.f.setUp(currentness_initializer=self.currentness, maximum_calls=maximum_calls)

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

    def test_uncertain_effect_preserves_canonical_run_and_tool_move(self):
        self.f.test_uncertain_remote_effect_stops_worker_and_preserves_running_move()
