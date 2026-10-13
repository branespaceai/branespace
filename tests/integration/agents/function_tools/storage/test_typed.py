"""Actual registered typed dispatch and grants on selected persistence."""

import os
import unittest
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.local import LocalFunctionToolExecutor
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.agents.tools.preparation.tools import resolve_typed_tool_projection
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.admission import test_run_admission as authority
from tests.integration.agents.function_tools.execution import test_local_execution as execution
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture


class SelectedTypedFixture(journal_fixture.SelectedJournalFixture):
    authority_rows = authority.FunctionToolRunAdmissionTests.authority_rows
    read_document = execution.LocalFunctionToolExecutionTests.read_document
    settlement_reader = staticmethod(execution.LocalFunctionToolExecutionTests.settlement_reader)
    invoke = execution.LocalFunctionToolExecutionTests.invoke
    tool_move = execution.LocalFunctionToolExecutionTests.tool_move
    record = execution.LocalFunctionToolExecutionTests.record

    def arrange(self):
        self.arrange_runtime()
        self.behavior = "succeeded"
        self.provider_calls, self.calls = [], []
        self.boundary_failure = False
        self.outer, self.bindings, self.evidence = authority.registered_evidence(
            tool_handler=self.read_document,
            document_package=execution.local_package(),
        )
        scope = TypedToolReadAuthorityScope(self.bindings.bindings[0])
        self.leaf = FunctionToolLeafScope(scope.schema_id, scope.payload)
        self.gate = self.new_gate()
        self.addCleanup(self.gate.close)
        self.grants = ScopedPermissionGrantService(
            grants=self.storage.scoped_permissions,
            events=self.storage.events,
            transactions=self.storage,
        )
        self.invocations = self.storage.tool_invocations

    def new_gate(self, **changes):
        arguments = dict(
            storage=self.storage,
            expected_history=self.history,
            binding=self.outer,
            job_id=self.parents["job_id"],
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            leaf_scopes=(self.leaf,),
            read_current_boundary=self.current_boundary,
        )
        return FunctionToolRunAdmission(**(arguments | changes))

    def current_boundary(self, scope, selected_bindings):
        self.storage.require_participants(scope)
        self.assertTrue(set(selected_bindings) <= {item.digest for item in self.bindings.bindings})
        self.calls.append("outer_worker_and_selected_provider_currentness")
        if self.boundary_failure:
            raise ValueError("private-boundary-diagnostic")
        return self.evidence

    def grant(self, *, omit=(), caller=None):
        for capability, risk, scope in self.authority_rows():
            if scope.schema_id not in omit:
                self.grants.grant(
                    caller_plugin_id=caller or self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    authority_scope=scope.payload,
                    actor_id="fixture.operator",
                )

    def derive(self):
        with runtime_currentness_transaction(self.storage) as scope:
            return self.gate.derive_requirements(scope=scope)

    def revoke(self, selected):
        # A second real session changes canonical authority after this gate was
        # created, proving that the retained gate does not cache grant status.
        with self.reopen().session() as writer:
            service = ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            )
            for capability, risk, scope in selected:
                service.revoke(
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    actor_id="fixture.operator",
                )

    def revoke_leaf(self):
        self.revoke((self.authority_rows()[1],))

    def prepare_execution(self, *, with_fixture_approval=True):
        self.grant()
        (requirement,) = self.derive()
        self.prepared = ToolOperationApproval(
            authority.approval_payload(self.bindings)
            | self.parents
            | {
                "agent_use_scope_digest": self.gate.agent_use_scopes[0].digest,
                "leaf_consumer_requirement_digest": requirement.digest,
                "leaf_scope_schema_id": self.leaf.schema_id,
                "leaf_scope_digest": self.leaf.digest,
            }
        )
        self.approved = self.approve_via_presenter() if with_fixture_approval else self.prepared
        self.journal = FunctionToolInvocationJournal(
            storage=self.storage,
            expected_history=self.history,
            bindings=self.bindings,
            limits=RunToolLimits.from_bindings(
                self.bindings, issued_at=authority.ISSUED, deadline=authority.DEADLINE
            ),
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            requirements=(requirement,),
            agent_use_scopes=self.gate.agent_use_scopes,
            leaf_scopes=((self.leaf.schema_id, self.leaf.digest),),
            model_scope=self.gate.model_scope,
            require_current=self.gate.require_current,
            require_settlement_current=self.gate.require_settlement_current,
            utc_now=lambda: datetime.fromisoformat(authority.NOW),
        )
        self.addCleanup(self.journal.close)
        self.custody = RunToolCustody(
            bindings=self.bindings,
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            model_scope=self.gate.model_scope,
            tool_scopes=self.gate.agent_use_scopes,
            expires_at=authority.DEADLINE,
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

    def release(self, ordinal=1):
        with runtime_currentness_transaction(self.storage) as scope:
            self.gate.require_model_release(
                scope=scope,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        return self.custody.release_for_model(
            self.custody.transcript_handle(),
            model_scope=self.gate.model_scope,
            source_scopes=self.gate.agent_use_scopes,
            model_call_ordinal=ordinal,
            deadline=authority.DEADLINE,
            now=authority.NOW,
        )


class SelectedTypedContract(SelectedTypedFixture):
    def test_real_registered_read_settles_before_releasing_only_projected_fields(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_registered_read_keeps_exact_agent_attribution_and_releases_only_projected_result(
            self
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (record,) = reader.tool_invocations.list_for_run(self.parents["run_id"])
            self.assertEqual(record.settlement["settlement"], "succeeded")
            for capability, risk, scope in self.authority_rows():
                grant, revision = reader.scoped_permissions.get_current_with_event_revision(
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                )
                self.assertEqual(grant.status.value, "active")
                self.assertIsInstance(revision, int)

    def test_every_grant_is_required_before_a_leaf_requirement_can_be_derived(self):
        self.arrange()
        for _, _, scope in self.authority_rows():
            with self.subTest(scope=scope.schema_id):
                self.grant(omit=(scope.schema_id,))
                with self.assertRaisesRegex(
                    FunctionToolAdmissionError, "tool_scoped_grant_required"
                ):
                    self.derive()
                self.revoke(self.authority_rows())
        self.grant()
        (requirement,) = self.derive()
        self.assertEqual(requirement.payload["capability_name"], "document.read")
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)
        self.assertEqual(self.provider_calls, [])

    def test_host_and_provider_grants_cannot_substitute_for_the_agent_caller(self):
        self.arrange()
        for caller in (
            self.bindings.bindings[0].payload["provider_plugin_id"],
            "ai.branespace.core.remote_tool_catalog_caller",
        ):
            self.grant(caller=caller)
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"):
            self.derive()
        self.assertEqual(self.provider_calls, [])

    def test_projection_without_canonical_grant_event_cannot_authorize(self):
        self.arrange()
        with self.storage.transaction():
            for capability, risk, scope in self.authority_rows():
                self.storage.scoped_permissions.grant(
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    authority_scope=scope.payload,
                    granted_by="fixture.operator",
                )
        before = self.events.list_events()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "^tool_run_admission_unavailable$"):
            self.derive()
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.provider_calls, [])

    def test_stale_provider_and_steward_evidence_cannot_derive_authority(self):
        self.arrange()
        authority.FunctionToolRunAdmissionTests.test_stale_provider_package_policy_and_steward_never_derive_a_requirement(
            self
        )

    def test_current_worker_and_model_contracts_remain_mandatory(self):
        self.arrange()
        authority.FunctionToolRunAdmissionTests.test_model_consumer_and_worker_facet_never_use_the_dynamic_leaf_exception(
            self
        )

    def test_currentness_callback_failure_is_redacted_before_any_tool_move(self):
        self.arrange()
        self.grant()
        before = self.events.list_events()
        self.boundary_failure = True
        with self.assertRaisesRegex(FunctionToolAdmissionError, "^tool_run_admission_unavailable$"):
            self.derive()
        self.assertEqual(self.events.list_events(), before)
        self.assertEqual(self.provider_calls, [])

    def test_foreign_history_and_mixed_transaction_composition_cannot_construct_gate(self):
        self.arrange()
        history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(CoreStorageUnavailable):
            self.new_gate(expected_history=history)
        with self.assertRaises(FunctionToolAdmissionError):
            self.new_gate(transactions=self.storage.transactions)

    def test_foreign_scope_and_replaced_participants_cannot_check_authority(self):
        self.arrange()
        self.grant()
        with self.reopen().session() as other:
            with other.transaction() as scope, self.assertRaises(TransactionScopeError):
                self.gate.derive_requirements(scope=scope)
            with (
                patch.object(self.storage, "scoped_permissions", other.scoped_permissions),
                self.assertRaises(TransactionScopeError),
            ):
                self.derive()
            # The authority gate independently retains its exact participants;
            # replacing one after the session admitted its writer also fails.
            with (
                runtime_currentness_transaction(self.storage) as scope,
                patch.object(self.storage, "scoped_permissions", other.scoped_permissions),
                self.assertRaises(FunctionToolAdmissionError),
            ):
                self.gate.derive_requirements(scope=scope)
        self.assertEqual(self.provider_calls, [])

    def test_history_is_rechecked_before_derivation(self):
        self.arrange()
        self.grant()
        self.gate._history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(CoreStorageUnavailable):
            self.derive()
        self.assertEqual(self.provider_calls, [])

    def test_selected_model_session_rejects_legacy_connection_join(self):
        self.arrange()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_model_session_invalid"):
            self.gate.require_model_session(
                storage=self.storage,
                expected_history=self.history,
                connection=None,
                transactions=self.storage.transactions,
                binding_digest=self.outer.digest,
                job_id=self.parents["job_id"],
                run_id=self.parents["run_id"],
                worker_generation=self.parents["worker_generation"],
            )

    def test_revocation_before_dispatch_prevents_provider_effect(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_late_revocation_settles_without_calling_the_provider(
            self
        )

    def test_revocation_after_settlement_prevents_result_release(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_successful_material_cannot_be_released_after_its_leaf_grant_is_revoked(
            self
        )

    def test_known_typed_failure_is_settled_before_model_release(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_known_typed_failure_completes_move_and_is_normal_model_evidence(
            self
        )

    def test_unclassified_reply_stays_unresolved_and_cannot_retry(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_unclassified_reply_preserves_running_prefix_and_never_retries(
            self
        )

    def test_raw_exception_cannot_become_settlement_or_leak_private_diagnostic(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_raw_provider_exception_never_becomes_a_known_failed_observation(
            self
        )

    def test_lost_dispatch_acknowledgement_cannot_call_provider(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_lost_dispatch_acknowledgement_cannot_use_cached_absence(
            self
        )

    def test_lost_settlement_acknowledgement_erases_staged_result_without_replay(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_lost_settlement_acknowledgement_keeps_canonical_truth_and_erases_staged_result(
            self
        )


class SQLiteTypedTests(SelectedTypedContract, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedTests(SelectedTypedContract, unittest.TestCase):
    setUp = journal_fixture.PostgreSQLJournalTests.setUp
    reopen = journal_fixture.PostgreSQLJournalTests.reopen
