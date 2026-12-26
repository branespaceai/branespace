"""Registered local reads through approval, grants, intent, dispatch and custody.

The host fixture recognizes one exact test contract and fixed collection scope.
This is an empirical local effect path, not a production generic scope resolver.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.admission import FunctionToolLeafScope
from branespace.app.services.agents.tools.execution.custody import (
    RunToolCustody,
    ToolCustodyError,
)
from branespace.app.services.agents.tools.execution.local import (
    LocalFunctionToolExecutor,
    LocalToolExecutionError,
    LocalToolSettlement,
    LocalToolSettlementUnavailable,
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_typed_tool_projection,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolResultHandle
from tests.contract.tools.agent.test_policy_and_projections import package_payload
from tests.contract.tools.agent.test_run_approvals import DEADLINE, NOW
from tests.integration.agents.function_tools.admission import (
    test_invocation_journal as journal_fixture,
)
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)
from tests.integration.agents.function_tools.admission import (
    test_run_admission as admission_fixture,
)
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture

PRIVATE_TEXT = "fixture private document text"
PRIVATE_DIAGNOSTIC = "fixture-private-provider-diagnostic"


def local_package():
    value = package_payload()
    value["semantic_profile"]["document"] += (
        " Outcome is an independent typed settlement of the collection read: "
        "succeeded, rejected, unavailable, failed, or unknown. All known outcomes "
        "are read-only. The outcome and private_trace fields are never model evidence."
    )
    schema = value["response_schema"]["schema"]
    schema["properties"]["outcome"] = {
        "type": "string",
        "enum": ["succeeded", "rejected", "unavailable", "failed", "unknown"],
    }
    schema["required"].append("outcome")
    return value


class LocalFunctionToolExecutionTests(unittest.TestCase):
    create = store_fixture.ToolOperationApprovalStoreTests.create
    new_gate = admission_fixture.FunctionToolRunAdmissionTests.new_gate
    gate_inputs = admission_fixture.FunctionToolRunAdmissionTests.gate_inputs
    current_boundary = admission_fixture.FunctionToolRunAdmissionTests.current_boundary
    authority_rows = admission_fixture.FunctionToolRunAdmissionTests.authority_rows
    grant = admission_fixture.FunctionToolRunAdmissionTests.grant
    grant_authorities = admission_fixture.FunctionToolRunAdmissionTests.grant_authorities
    derive = admission_fixture.FunctionToolRunAdmissionTests.derive
    approved_journal = admission_fixture.FunctionToolRunAdmissionTests.approved_journal
    revoke_leaf = admission_fixture.FunctionToolRunAdmissionTests.revoke_leaf

    def setUp(self):
        store_fixture.ToolOperationApprovalStoreTests.setUp(self)
        self.behavior = "succeeded"
        self.provider_calls, self.calls = [], []
        self.boundary_failure = False
        self.outer, self.bindings, self.evidence = admission_fixture.registered_evidence(
            tool_handler=self.read_document,
            document_package=local_package(),
            execution=getattr(self, "execution_context", False),
        )
        from branespace.kernel.domain.tools.agent.authority.execution_authority import (
            TypedToolExecutionAuthorityScope,
        )
        from branespace.kernel.domain.tools.agent.authority.read_authority import (
            TypedToolReadAuthorityScope,
        )

        scope_type = (
            TypedToolExecutionAuthorityScope
            if getattr(self, "execution_context", False)
            else TypedToolReadAuthorityScope
        )
        scope = scope_type(self.bindings.bindings[0])
        self.leaf = FunctionToolLeafScope(scope.schema_id, scope.payload)
        self.gate = self.new_gate()
        self.addCleanup(self.gate.close)
        self.grants = SQLiteScopedPermissionGrantStore(self.connection)
        self.approved, self.journal = self.approved_journal()
        self.invocations = SQLiteToolInvocationStore(
            self.connection, transactions=self.transactions
        )
        self.custody = RunToolCustody(
            bindings=self.bindings,
            run_id=self.approved.payload["run_id"],
            worker_generation=self.approved.payload["worker_generation"],
            model_scope=self.gate.model_scope,
            tool_scopes=self.gate.agent_use_scopes,
            expires_at=DEADLINE,
        )
        self.addCleanup(self.custody.close)
        self.proposal = self.custody.admit_proposal(
            source_model_move_id=self.approved.payload["source_model_move_id"],
            model_call_id=self.approved.payload["proposal_id"],
            tool_alias="tool_0001",
            arguments_json='{"document_id":"private-request-marker"}',
        )
        self.resolved = resolve_typed_tool_projection(
            self.evidence.runtime,
            projection_id=self.bindings.bindings[0].payload["projection_id"],
        )
        self.executor = LocalFunctionToolExecutor(
            bindings=self.bindings,
            custody=self.custody,
            journal=self.journal,
            prepared=((self.resolved, self.settlement_reader),),
        )
        self.addCleanup(self.executor.close)

    def read_document(self, request):
        # Host test instrumentation observes the real registered handler boundary.
        record = self.invocations.get(request.invocation_id)
        self.assertIsNotNone(record.dispatch)
        self.assertEqual(
            self.store.get_by_id(self.approved.payload["approval_id"]).payload["state"], "consumed"
        )
        self.provider_calls.append(request)
        if self.behavior == "raise":
            raise RuntimeError(PRIVATE_DIAGNOSTIC)
        return {
            "schema_version": 1,
            "text": False if self.behavior == "malformed" else PRIVATE_TEXT,
            "private_trace": PRIVATE_DIAGNOSTIC,
            "outcome": "succeeded" if self.behavior == "malformed" else self.behavior,
        }

    @staticmethod
    def settlement_reader(response):
        # A host-owned reader of this fixture's exact contract; no exception or
        # arbitrary provider diagnostic is treated as settlement evidence.
        outcome = response["outcome"]
        if outcome == "unknown":
            return None
        if outcome == "succeeded":
            return LocalToolSettlement("succeeded")
        return LocalToolSettlement(
            "failed",
            {"rejected": "rejected", "unavailable": "unavailable", "failed": "provider_failed"}[
                outcome
            ],
            diagnostic_code={
                "rejected": "tool_rejected",
                "unavailable": "provider_unavailable",
                "failed": "provider_failed",
            }[outcome],
        )

    def invoke(self, **kwargs):
        return self.executor.invoke(
            proposal=self.proposal.handle,
            tool=self.proposal.tool,
            arguments=self.proposal.arguments,
            approval=self.approved,
            **kwargs,
        )

    def tool_move(self):
        return self.runtime_store.list_moves_for_run(self.approved.payload["run_id"])[-1]

    def record(self):
        return self.invocations.get(self.tool_move().payload["invocation_id"])

    def release(self, ordinal=1):
        with self.run_storage.read("fixture_model_release") as phase:
            self.gate.require_model_release(
                scope=phase.scope,
                phase=phase,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        return self.custody.release_for_model(
            self.custody.transcript_handle(),
            model_scope=self.gate.model_scope,
            source_scopes=self.gate.agent_use_scopes,
            model_call_ordinal=ordinal,
            deadline=DEADLINE,
            now=NOW,
        )

    def test_registered_read_keeps_exact_agent_attribution_and_releases_only_projected_result(self):
        result = self.invoke()
        self.assertIs(type(result.result), ToolResultHandle)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(self.provider_calls), 1)

        request = self.provider_calls[0]
        self.assertEqual(request.caller_plugin_id, self.outer.payload["agent_provider_plugin_id"])
        self.assertNotEqual(request.caller_plugin_id, request.selected_provider_plugin_id)
        self.assertEqual(
            dict(request.payload), {"schema_version": 1, "document_id": "private-request-marker"}
        )
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["settlement"], "succeeded")
        exchange = self.release()
        self.assertEqual([entry["kind"] for entry in exchange], ["proposal", "success"])
        self.assertEqual(json.loads(exchange[-1]["canonical_json_content"]), {"text": PRIVATE_TEXT})
        self.assertNotIn(PRIVATE_DIAGNOSTIC, repr(exchange))
        facts = repr([event.payload for event in self.events.list_events()])
        for marker in (PRIVATE_TEXT, PRIVATE_DIAGNOSTIC, "private-request-marker"):
            self.assertNotIn(marker, facts)
        with self.assertRaises(ToolCustodyError):
            self.invoke()
        self.assertEqual(len(self.provider_calls), 1)

    def test_known_typed_failure_completes_move_and_is_normal_model_evidence(self):
        self.behavior = "failed"
        result = self.invoke()
        self.assertIsNone(result.result)
        self.assertEqual(result.observation.payload["failure_kind"], "provider_failed")
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["effect_certainty"], "no_effect")
        self.assertEqual(
            self.runtime_store.get_run(self.approved.payload["run_id"]).state, RunState.RUNNING
        )
        exchange = self.release()
        self.assertEqual(exchange[-1]["kind"], "failure")
        self.assertEqual(exchange[-1]["recovery"], "continue")
        self.assertNotIn(PRIVATE_DIAGNOSTIC, repr(exchange))

    def test_known_failure_then_fresh_approved_proposal_invokes_once_again(self):
        self.behavior = "failed"
        self.invoke()
        self.release()
        journal_fixture.ToolInvocationJournalTests.next_proposal(self)
        self.approved = SelectedJournalFixture.approve_via_presenter(self)
        self.proposal = self.custody.admit_proposal(
            source_model_move_id=self.approved.payload["source_model_move_id"],
            model_call_id=self.approved.payload["proposal_id"],
            tool_alias="tool_0001",
            arguments_json='{"document_id":"private-request-marker"}',
        )
        self.behavior = "succeeded"
        result = self.invoke()
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(self.provider_calls), 2)
        self.assertNotEqual(
            self.provider_calls[0].invocation_id, self.provider_calls[1].invocation_id
        )
        self.assertEqual(
            [item["kind"] for item in self.release(2)],
            ["proposal", "failure", "proposal", "success"],
        )
        self.assertEqual(
            [move.state for move in self.runtime_store.list_moves_for_run(self.parents["run_id"])],
            [MoveState.COMPLETED] * 4,
        )

    def test_unclassified_reply_preserves_running_prefix_and_never_retries(self):
        self.behavior = "unknown"
        with self.assertRaisesRegex(
            ToolInvocationOutcomeUnknown, "^tool_invocation_outcome_unknown$"
        ):
            self.invoke()
        self.assertEqual(self.tool_move().state, MoveState.RUNNING)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(
            self.runtime_store.get_job(self.approved.payload["job_id"]).state, JobState.RUNNING
        )
        with self.assertRaises(LocalToolExecutionError):
            self.invoke()
        self.assertEqual(len(self.provider_calls), 1)

    def test_raw_provider_exception_never_becomes_a_known_failed_observation(self):
        self.behavior = "raise"
        with (
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as captured,
            self.assertRaisesRegex(
                ToolInvocationOutcomeUnknown, "^tool_invocation_outcome_unknown$"
            ),
        ):
            self.invoke()
        message = " ".join(captured.output)
        self.assertIn("run=" + self.parents["run_id"], message)
        self.assertIn("host_sites=app.services.agents.tools.execution.local:", message)
        self.assertNotIn(PRIVATE_DIAGNOSTIC, message)
        self.assertNotIn(PRIVATE_TEXT, message)
        self.assertNotIn("private-request-marker", message)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(self.tool_move().state, MoveState.RUNNING)
        self.assertFalse(self.custody._results)

    def test_malformed_typed_reply_is_unclassified_without_a_false_completion(self):
        self.behavior = "malformed"
        with self.assertRaises(ToolInvocationOutcomeUnknown):
            self.invoke()
        self.assertEqual(self.tool_move().state, MoveState.RUNNING)
        self.assertIsNone(self.record().settlement)
        self.assertFalse(self.custody._results)

    def test_result_over_reserved_bytes_is_a_known_no_effect_response_failure(self):
        result = self.invoke(result_limit_bytes=8)
        self.assertIsNone(result.result)
        self.assertEqual(result.observation.payload["failure_kind"], "response_invalid")
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["result_bytes"], 0)

    def test_late_revocation_settles_without_calling_the_provider(self):
        mark = self.journal.mark_dispatch_started

        def revoked(seal, *, retry_storage_admission):
            self.revoke_leaf()
            return mark(seal, retry_storage_admission=retry_storage_admission)

        with patch.object(self.journal, "mark_dispatch_started", side_effect=revoked):
            result = self.invoke()
        self.assertEqual(self.provider_calls, [])
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        self.assertIsNone(self.record().dispatch)
        self.assertEqual(self.release()[-1]["kind"], "failure")

    def test_successful_material_cannot_be_released_after_its_leaf_grant_is_revoked(self):
        self.invoke()
        self.revoke_leaf()
        with self.assertRaisesRegex(RuntimeError, "tool_scoped_grant_required"):
            self.release()

    def test_lost_dispatch_acknowledgement_cannot_use_cached_absence(self):
        mark = self.journal.mark_dispatch_started

        def lost_acknowledgement(seal, *, retry_storage_admission):
            with patch.object(
                self.journal, "_read_record", side_effect=RuntimeError(PRIVATE_DIAGNOSTIC)
            ):
                return mark(seal, retry_storage_admission=retry_storage_admission)

        with (
            patch.object(self.journal, "mark_dispatch_started", side_effect=lost_acknowledgement),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.provider_calls, [])
        self.assertIsNotNone(self.record().dispatch)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(self.tool_move().state, MoveState.RUNNING)

    def test_lost_settlement_acknowledgement_keeps_canonical_truth_and_erases_staged_result(self):
        settle = self.journal.settle

        def lost_acknowledgement(seal, **kwargs):
            with patch.object(
                self.journal, "_read_record", side_effect=RuntimeError(PRIVATE_DIAGNOSTIC)
            ):
                return settle(seal, **kwargs)

        with (
            patch.object(self.journal, "settle", side_effect=lost_acknowledgement),
            self.assertRaisesRegex(
                LocalToolSettlementUnavailable, "^local_tool_settlement_unavailable$"
            ),
        ):
            self.invoke()
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["settlement"], "succeeded")
        self.assertFalse(self.custody._results)
        self.assertIsNone(self.custody._staged_result)
        self.assertEqual(len(self.provider_calls), 1)


class TypedExecutionContextSettlementTests(unittest.TestCase):
    """An arbitrary effectful package needs no host service or business-specific reader."""

    execution_context = True
    create = store_fixture.ToolOperationApprovalStoreTests.create
    setUp = LocalFunctionToolExecutionTests.setUp
    new_gate = LocalFunctionToolExecutionTests.new_gate
    gate_inputs = LocalFunctionToolExecutionTests.gate_inputs
    current_boundary = LocalFunctionToolExecutionTests.current_boundary
    authority_rows = LocalFunctionToolExecutionTests.authority_rows
    grant = LocalFunctionToolExecutionTests.grant
    grant_authorities = LocalFunctionToolExecutionTests.grant_authorities
    derive = LocalFunctionToolExecutionTests.derive
    approved_journal = LocalFunctionToolExecutionTests.approved_journal
    revoke_leaf = LocalFunctionToolExecutionTests.revoke_leaf
    settlement_reader = staticmethod(LocalFunctionToolExecutionTests.settlement_reader)
    invoke = LocalFunctionToolExecutionTests.invoke
    tool_move = LocalFunctionToolExecutionTests.tool_move
    record = LocalFunctionToolExecutionTests.record

    def read_document(self, envelope, context):
        self.assertIsNotNone(self.invocations.get(envelope.invocation_id).dispatch)
        self.provider_calls.append(envelope)
        self.context = context
        if self.behavior != "missing_receipt":
            context.complete(
                {
                    "settlement": "failed" if self.behavior == "failed" else "succeeded",
                    "effect_certainty": "confirmed",
                    "failure_kind": "provider_failed" if self.behavior == "failed" else None,
                    "recovery": "stop" if self.behavior == "failed" else "engine_may_replan",
                    "diagnostic_code": "provider_failed" if self.behavior == "failed" else None,
                }
            )
        if self.behavior == "raise_after_receipt":
            raise RuntimeError(PRIVATE_DIAGNOSTIC)
        return {
            "schema_version": 1,
            "text": False if self.behavior == "malformed" else PRIVATE_TEXT,
            "private_trace": PRIVATE_DIAGNOSTIC,
            "outcome": "succeeded",
        }

    def test_arbitrary_effectful_callback_settles_confirmed_without_host_services(self):
        result = self.invoke()
        self.assertEqual(result.observation.payload["effect_certainty"], "confirmed")
        self.assertEqual(self.record().settlement["effect_certainty"], "confirmed")
        self.assertEqual(self.tool_move().state, MoveState.COMPLETED)
        with self.assertRaises(RuntimeError):
            self.context.complete({})

    def test_missing_receipt_preserves_durable_dispatch_without_known_settlement(self):
        self.behavior = "missing_receipt"
        with self.assertRaises(ToolInvocationOutcomeUnknown):
            self.invoke()
        self.assertIsNotNone(self.record().dispatch)
        self.assertIsNone(self.record().settlement)

    def test_exception_after_receipt_is_unknown_and_never_disclosed(self):
        self.behavior = "raise_after_receipt"
        with self.assertRaises(ToolInvocationOutcomeUnknown):
            self.invoke()
        self.assertIsNone(self.record().settlement)
        self.assertFalse(self.custody._results)

    def test_oversized_projection_keeps_confirmed_effect_and_stops(self):
        result = self.invoke(result_limit_bytes=4)
        self.assertEqual(result.observation.payload["settlement"], "failed")
        self.assertEqual(result.observation.payload["effect_certainty"], "confirmed")
        self.assertEqual(result.observation.payload["recovery"], "stop")

    def test_confirmed_provider_failure_is_durable_and_stops(self):
        self.behavior = "failed"
        result = self.invoke()
        self.assertEqual(result.observation.payload["settlement"], "failed")
        self.assertEqual(self.record().settlement["recovery"], "stop")

    def test_schema_invalid_response_retains_confirmed_effect_and_stops(self):
        self.behavior = "malformed"
        result = self.invoke()
        self.assertEqual(result.observation.payload["settlement"], "failed")
        self.assertEqual(result.observation.payload["failure_kind"], "response_invalid")
        record = self.record()
        self.assertIsNotNone(record.dispatch)
        self.assertEqual(record.settlement["effect_certainty"], "confirmed")
        self.assertEqual(record.settlement["recovery"], "stop")
        self.assertIsNone(result.result)
        self.assertEqual(len(self.provider_calls), 1)
