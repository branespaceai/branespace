"""Actual function-tool worker joined to the canonical aggregate terminalizer."""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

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
    SequentialAgentRunTerminalIntegrityFence,
    _mint_clean_sequential_worker_termination_proof,
    _mint_known_sequential_worker_termination_proof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.support.extensions.mcp_gateway import reply


class FunctionToolTerminalizationTests(unittest.TestCase):
    def setUp(self):
        self.h = host_fixture.FunctionToolWorkerHostSessionTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp(maximum_calls=1)
        self.f, self.host = self.h.f, self.h.host

    def terminalizer(self):
        h = self.f.h
        self.delegations = SQLiteSequentialRunDelegationStore(
            h.connection, transactions=h.transactions
        )
        fence = SequentialAgentRunTerminalIntegrityFence(
            transactions=h.transactions,
            events=h.events,
            relations=h.moves._relations,
            computer_operations=SQLiteSequentialRunComputerExecutionStore(
                h.connection, transactions=h.transactions
            ),
            computer_approvals=SQLiteSequentialComputerOperationApprovalStore(
                h.connection, transactions=h.transactions
            ),
            currentness=self.h.live,
        )
        return SequentialAgentRunTerminalizer(
            runtime_store=h.store,
            runtime=RuntimeService(runtime=h.store, events=h.events, transactions=h.transactions),
            events=h.events,
            delegations=self.delegations,
            transactions=h.transactions,
            fence=fence,
        )

    def run_worker(self):
        self.host.mark_worker_execution_started()
        try:
            return self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.host)
        finally:
            self.host.mark_worker_execution_returned()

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
        h = self.f.h
        with h.transactions.transaction() as scope:
            self.require_facts_in_transaction(terminalizer, snapshot, scope)

    def require_facts_in_transaction(self, terminalizer, snapshot, scope):
        h = self.f.h
        terminalizer._fence.require_terminalizable_in_current_transaction(
            scope=scope,
            job=h.store.get_job(h.job.id),
            run=h.store.get_run(h.run.id),
            delegation=self.delegations.get(h.claim.delegation.delegation_id),
            moves=h.store.list_moves_for_run(h.run.id),
            lifecycle=snapshot,
            terminal_kind="completed",
            reason_code="provider handler returned a JSON object.",
        )

    def test_terminal_currentness_cannot_reopen_callbacks_and_distinguishes_lost_observation(self):
        self.f.responses = [worker_fixture.FINAL]
        self.host.mark_worker_execution_started()
        try:
            self.f.worker.execute(semantic_input=self.f.semantic, host_callbacks=self.host)
        finally:
            self.host.mark_worker_execution_returned()
        self.f.worker.close()
        self.host.freeze()
        h, live = self.f.h, self.h.live
        values = dict(
            phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            job=h.store.get_job(h.job.id),
            run=h.store.get_run(h.run.id),
            delegation=live._delegations.get(h.claim.delegation.delegation_id),
        )
        with h.transactions.transaction() as scope:
            self.assertIs(
                live.inspect_lifecycle_currentness(**values), SEQUENTIAL_EXECUTION_CURRENT
            )
            with self.assertRaises(FunctionToolSessionUnavailable):
                live.read_current_boundary(scope, ())
            with patch.object(
                type(live._computer),
                "inspect_fixture_computer_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            ):
                self.assertIs(
                    live.inspect_lifecycle_currentness(**values),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
        self.assertIs(
            live.inspect_lifecycle_currentness(**values),
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        )
        self.assertIs(
            live.inspect_lifecycle_currentness(
                **(
                    values
                    | {"phase": SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK}
                )
            ),
            SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
        )
        authority = h.admission.context_egress_scope
        service = ScopedPermissionGrantService(
            grants=h.grants, events=h.events, transactions=h.transactions
        )
        with h.transactions.transaction() as scope:
            service.revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=h.identity.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="local.node.operator",
            )
        with h.transactions.transaction():
            self.assertIs(
                live.inspect_lifecycle_currentness(**values),
                SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            )
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)

    def test_actual_model_tool_model_run_closes_once_after_clean_worker_and_frozen_callbacks(self):
        provider_result, _, seen = self.h.execute()
        self.assertEqual(len(seen), 1)
        values = self.terminal_values() | {"provider_result": provider_result}
        terminalizer = self.terminalizer()
        h = self.f.h
        snapshot = self.host.freeze()
        self.require_facts(terminalizer, snapshot)
        result = terminalizer.terminalize_success(**values)
        self.assertEqual(
            (result.state, result.reason_code),
            ("succeeded", "provider handler returned a JSON object."),
        )
        self.assertEqual(result.response["move_count"], 3)
        self.assertIs(h.store.get_job(h.job.id).state, JobState.COMPLETED)
        self.assertIs(h.store.get_run(h.run.id).state, RunState.COMPLETED)
        self.assertTrue(
            all(move.state is MoveState.COMPLETED for move in h.store.list_moves_for_run(h.run.id))
        )
        self.assertIs(
            self.delegations.get(h.claim.delegation.delegation_id).state,
            SequentialRunDelegationState.CLOSED,
        )
        self.assertIsNotNone(h.events.get_event(result.terminal_event_id))
        repeated = terminalizer.terminalize_success(**values)
        self.assertEqual(repeated.state, "unavailable")
        self.assertEqual(repeated.reason_code, "structural_invalid")
        outer = tuple(
            event
            for event in h.events.list_events_by_type(
                event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
            )
            if event.payload["invocation_id"] == h.claim.job.payload["invocation_id"]
        )
        self.assertEqual(tuple(event.id for event in outer), (result.terminal_event_id,))

    def test_known_no_effect_tool_failure_still_completes_run(self):
        with patch.object(
            self.f.executor._network, "require_current", side_effect=RemoteNetworkPolicyUnavailable
        ):
            provider_result, _, seen = self.h.execute()
        self.assertEqual(seen, [])
        values = self.terminal_values()
        result = self.terminalizer().terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(result.state, "succeeded")
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.COMPLETED)
        tool = self.host.freeze().records[1]
        settlement = self.f.h.events.get_event(tool.terminal.terminal_event_ids[0])
        self.assertEqual(
            (settlement.payload["settlement"], settlement.payload["effect_certainty"]),
            ("failed", "no_effect"),
        )

    def test_call_then_budget_rejection_share_one_proposal_order_and_complete(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        provider_result, _, seen = self.h.execute()
        self.assertEqual(len(seen), 1)
        values = self.terminal_values()
        terminalizer, snapshot = self.terminalizer(), self.host.freeze()
        store = terminalizer._fence._function_tools._rejections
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
            self.require_facts(terminalizer, snapshot)
        result = terminalizer.terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.response["move_count"], 4)

    def test_lost_terminal_readback_withholds_answer_without_repeating_closure(self):
        self.f.responses = [worker_fixture.FINAL]
        provider_result = self.run_worker()
        values = self.terminal_values()
        terminalizer = self.terminalizer()
        with patch.object(
            terminalizer._fence,
            "require_terminal_readback",
            side_effect=RuntimeError("synthetic lost acknowledgement"),
        ):
            result = terminalizer.terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.response)
        self.assertIsNone(result.terminal_event_id)
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.COMPLETED)
        repeated = terminalizer.terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(repeated.state, "unavailable")
        self.assertIsNone(repeated.response)

    def test_denied_proposal_and_later_disabled_proposal_complete_without_tool_move(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        provider_result, receipt, seen = self.h.execute(decision="deny")
        self.assertEqual((receipt.state, seen), ("denied", []))
        values = self.terminal_values()
        result = self.terminalizer().terminalize_success(**values, provider_result=provider_result)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.response["move_count"], 3)
        self.assertTrue(
            all(record.role.value == "model_inference" for record in self.host.freeze().records)
        )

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

    def test_invalid_model_result_retains_fatal_failure_closure(self):
        self.f.responses = [worker_fixture.FINAL | {"unexpected": "private invalid result"}]
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.run_worker()
        values = self.terminal_values(clean=False)
        result = self.terminalizer().terminalize_failure(
            **values, reason_code="model_inference_failed"
        )
        self.assertEqual((result.state, result.reason_code), ("failed", "model_inference_failed"))
        self.assertIs(self.f.h.store.get_run(self.f.h.run.id).state, RunState.FAILED)
        self.assertIsNone(result.response)

    def test_orphan_foreign_and_pending_tool_facts_cannot_enter_terminal_snapshot(self):
        provider_result, _, _ = self.h.execute()
        values = self.terminal_values()
        snapshot, terminalizer, h = self.host.freeze(), self.terminalizer(), self.f.h
        invocation = next(iter(self.f.journal._records.values()))
        settlement = h.events.get_event(invocation.settlement_event_id)
        reserved = h.events.get_event(invocation.reservation_event_id)
        for event, source, payload in (
            (settlement, settlement.source, dict(settlement.payload)),
            (reserved, "synthetic.foreign_source", dict(reserved.payload)),
            (
                settlement,
                settlement.source,
                dict(settlement.payload) | {"invocation_id": str(uuid4())},
            ),
        ):
            with (
                self.subTest(
                    event=event.event_type,
                    source=source,
                    orphan=payload["invocation_id"]
                    != invocation.reservation.payload["invocation_id"],
                ),
                self.assertRaises(SequentialTerminalIntegrityError),
                h.transactions.transaction() as scope,
            ):
                h.events.append(
                    event_type=event.event_type,
                    source=source,
                    actor_id=event.actor_id,
                    payload=payload,
                )
                self.require_facts_in_transaction(terminalizer, snapshot, scope)
        original = invocation.reservation.approval.payload
        pending = ToolOperationApproval(
            dict(original)
            | {
                "approval_id": str(uuid4()),
                "challenge_id": str(uuid4()),
                "state": "prepared",
                "revision": 1,
                "source_model_move_id": snapshot.records[-1].move.id,
                "proposal_id": str(uuid4()),
                "presenter_decision_proof_digest": None,
            }
        )
        with (
            self.assertRaises(SequentialTerminalIntegrityError),
            h.transactions.transaction() as scope,
        ):
            terminalizer._fence._function_tools._approvals.create_prepared(
                scope=scope, approval=pending
            )
            self.require_facts_in_transaction(terminalizer, snapshot, scope)
        # A substituted live lifecycle receipt cannot identify the real Tool fact.
        tool = snapshot.records[1]
        substituted = replace(
            snapshot,
            records=(
                snapshot.records[0],
                replace(tool, intent=replace(tool.intent, intent_event_id=str(uuid4()))),
                snapshot.records[2],
            ),
        )
        with self.assertRaises(SequentialTerminalIntegrityError):
            self.require_facts(terminalizer, substituted)
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)
        self.assertEqual(
            terminalizer.terminalize_success(**values, provider_result=provider_result).state,
            "succeeded",
        )
