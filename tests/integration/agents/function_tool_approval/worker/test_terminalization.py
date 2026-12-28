"""Actual function-tool worker joined to the canonical aggregate terminalizer."""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialTerminalIntegrityError,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    _mint_clean_sequential_worker_termination_proof,
    _mint_known_sequential_worker_termination_proof,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_approval.worker.test_live_currentness import (
    revoke_context_grant,
)
from tests.support.extensions.mcp_gateway import reply


class FunctionToolTerminalizationTests(host_fixture.HostedWorkerFixture, unittest.TestCase):
    maximum_calls = 1

    def terminalizer(self):
        from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
            _terminalizer,
        )

        return _terminalizer(self.h.live)

    def terminal_values(self, *, clean=True):
        self.f.worker.close()
        mint = (
            _mint_clean_sequential_worker_termination_proof
            if clean
            else _mint_known_sequential_worker_termination_proof
        )
        proof = mint(
            session=self.f.worker,
            runtime_evidence=self.f.worker.clean_termination_evidence
            if clean
            else self.f.worker.termination_evidence,
            callbacks=self.host.freeze_callbacks(),
        )
        h = self.f.h
        return dict(
            job_id=h.job.id,
            run_id=h.run.id,
            delegation_id=h.claim.delegation.delegation_id,
            expected_delegation_revision=h.claim.delegation.revision,
            lifecycle_owner=self.host,
            worker=proof,
            recorded_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    def require_facts(self, terminalizer, snapshot):
        with terminalizer._terminal_writer("completed") as (phase, fence):
            self.require_facts_in_transaction(phase, fence, snapshot)

    def require_facts_in_transaction(self, phase, fence, snapshot):
        h = self.f.h
        fence.require_terminalizable_in_current_transaction(
            scope=phase.scope,
            job=phase.session.runtime.get_job(h.job.id),
            run=phase.session.runtime.get_run(h.run.id),
            delegation=phase.session.sequential_delegations.get(h.claim.delegation.delegation_id),
            moves=phase.session.runtime.list_moves_for_run(h.run.id),
            lifecycle=snapshot,
            terminal_kind="completed",
            reason_code="provider handler returned a JSON object.",
        )

    def test_terminal_currentness_cannot_reopen_callbacks_and_distinguishes_lost_observation(self):
        self.f.responses = [worker_fixture.FINAL]
        self.run_worker()
        self.f.worker.close()
        self.host.freeze()
        h, live = self.f.h, self.h.live
        values = dict(
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            job=h.store.get_job(h.job.id),
            run=h.store.get_run(h.run.id),
            delegation=h.claim.delegation,
        )
        with h.run_storage.write("test_terminal_currentness") as phase:
            self.assertIs(
                live.inspect_lifecycle_currentness(
                    **values, transaction_scope=phase.scope, storage_phase=phase
                ),
                SEQUENTIAL_EXECUTION_CURRENT,
            )
            with self.assertRaises(FunctionToolSessionUnavailable):
                live.read_current_boundary(phase.scope, (), phase=phase)
            with patch.object(
                type(live._computer),
                "inspect_fixture_computer_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            ):
                self.assertIs(
                    live.inspect_lifecycle_currentness(
                        **values, transaction_scope=phase.scope, storage_phase=phase
                    ),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
        self.assertIs(
            live.inspect_lifecycle_currentness(**values, storage_phase=None),
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        )
        with h.run_storage.write("test_terminal_currentness") as phase:
            self.assertIs(
                live.inspect_lifecycle_currentness(
                    **(
                        values
                        | {"phase": SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK}
                    ),
                    transaction_scope=phase.scope,
                    storage_phase=phase,
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            )
        self.assertTrue(revoke_context_grant(h, h.admission.context_egress_scope).grant_found)
        with h.run_storage.write("test_terminal_currentness") as phase:
            self.assertIs(
                live.inspect_lifecycle_currentness(
                    **values, transaction_scope=phase.scope, storage_phase=phase
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            )
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)

    def test_call_then_budget_rejection_share_one_proposal_order_and_complete(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        provider_result, _, seen = self.h.execute()
        self.assertEqual(len(seen), 1)
        values = self.terminal_values()
        terminalizer, snapshot = self.terminalizer(), self.host.freeze()
        with terminalizer._terminal_writer("completed") as (phase, fence):
            store = fence._function_tools._rejections
            receipts = store.list_for_run(self.f.h.run.id)
            self.assertEqual(len(receipts), 1)
            self.assertEqual(receipts[0].payload["proposal_ordinal"], 2)
            with (
                patch.object(
                    store,
                    "list_for_run",
                    return_value=(
                        replace(
                            receipts[0], payload=dict(receipts[0].payload) | {"proposal_ordinal": 3}
                        ),
                    ),
                ),
                self.assertRaises(SequentialTerminalIntegrityError),
            ):
                self.require_facts_in_transaction(phase, fence, snapshot)
        result = terminalizer.terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.response["move_count"], 4)

    def test_unknown_remote_effect_cannot_be_closed_as_a_worker_failure(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.h.execute(behavior=lambda body, _: reply(body, {"isError": True, "content": []}))
        values = self.terminal_values(clean=False)
        result = self.terminalizer().terminalize_failure(**values, reason_code="worker_failed")
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.RUNNING)
        self.assertIs(
            self.f.h.store.list_moves_for_run(self.f.h.run.id)[-1].state, MoveState.RUNNING
        )
        self.assertIsNone(result.terminal_event_id)
