"""Actual registered typed dispatch and grants on selected persistence."""

import json
import os
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    ToolDispatchStorageBusy,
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
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    RunToolLimits,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.admission import test_run_admission as authority
from tests.integration.agents.function_tools.execution import test_local_execution as execution
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture


class SelectedTypedFixture(journal_fixture.SelectedJournalFixture):
    authority_rows = authority.FunctionToolRunAdmissionTests.authority_rows
    settlement_reader = staticmethod(execution.LocalFunctionToolExecutionTests.settlement_reader)
    invoke = execution.LocalFunctionToolExecutionTests.invoke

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

    def new_gate(self, **changes):
        arguments = dict(
            storage=self.run_storage,
            expected_history=self.history,
            binding=self.outer,
            job_id=self.parents["job_id"],
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            leaf_scopes=(self.leaf,),
            read_initial_boundary=self.current_boundary,
            read_current_boundary=self.current_boundary,
        )
        return FunctionToolRunAdmission(**(arguments | changes))

    def current_boundary(self, scope, selected_bindings, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        self.assertTrue(set(selected_bindings) <= {item.digest for item in self.bindings.bindings})
        self.calls.append("outer_worker_and_selected_provider_currentness")
        if self.boundary_failure:
            raise ValueError("private-boundary-diagnostic")
        return self.evidence

    def grant(self, *, omit=(), caller=None):
        # Fixture authority is an ordinary service mutation, not a closed Run command.
        with self.reopen().session() as session, session.transaction() as transaction_scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            for capability, risk, scope in self.authority_rows():
                if scope.schema_id not in omit:
                    service.grant_in_current_transaction(
                        scope=transaction_scope,
                        caller_plugin_id=caller or self.outer.payload["agent_provider_plugin_id"],
                        capability_name=capability,
                        risk_class=risk,
                        authority_scope_schema_id=scope.schema_id,
                        authority_scope_digest=scope.digest,
                        authority_scope=scope.payload,
                        actor_id="fixture.operator",
                    )

    def derive(self):
        with self.run_storage.write("derive_tool_requirements") as phase:
            return self.gate.derive_requirements(phase=phase, scope=phase.scope)

    def revoke(self, selected):
        # A fresh session changes canonical authority after gate construction.
        with self.reopen().session() as session, session.transaction() as transaction_scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            for capability, risk, scope in selected:
                service.revoke_in_current_transaction(
                    scope=transaction_scope,
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    actor_id="fixture.operator",
                )

    def tool_move(self):
        return self.move_rows()[-1]

    def record(self):
        with self.run_storage.read("fixture_invocation") as phase:
            move = phase.session.runtime.list_moves_for_run(self.parents["run_id"])[-1]
            return phase.session.tool_invocations.get(move.payload["invocation_id"])

    def revoke_leaf(self):
        self.revoke((self.authority_rows()[1],))

    def parent_run(self):
        with self.run_storage.read("fixture_parent_run") as phase:
            return phase.session.runtime.get_run(self.parents["run_id"])

    def parent_job(self):
        with self.run_storage.read("fixture_parent_job") as phase:
            return phase.session.runtime.get_job(self.parents["job_id"])

    def read_document(self, request):
        # Host test instrumentation observes the real registered handler boundary.
        self.assertIsNone(self.run_storage._phase)
        if getattr(self.provider, "connection_owner", None) is not None:
            self.assertEqual(self.provider.connection_owner.state().active, 0)
        with self.run_storage.read("fixture_handler_observation") as phase:
            record = phase.session.tool_invocations.get(request.invocation_id)
        self.assertIsNotNone(record.dispatch)
        self.assertEqual(
            self.approval_row(self.approved.payload["approval_id"]).payload["state"], "consumed"
        )
        self.provider_calls.append(request)
        if self.behavior == "raise":
            raise RuntimeError(execution.PRIVATE_DIAGNOSTIC)
        return {
            "schema_version": 1,
            "text": False if self.behavior == "malformed" else execution.PRIVATE_TEXT,
            "private_trace": execution.PRIVATE_DIAGNOSTIC,
            "outcome": "succeeded" if self.behavior == "malformed" else self.behavior,
        }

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
            storage=self.run_storage,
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
        with self.run_storage.write("model_release") as phase:
            self.gate.require_model_release(
                phase=phase,
                scope=phase.scope,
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


class ContendedTypedDispatchFixture(SelectedTypedFixture):
    def exercise_contended_marker(self, hold_writer, *, refusals):
        self.arrange()
        self.parents.update(approval_id=str(uuid4()), challenge_id=str(uuid4()))
        self.prepare_execution()
        writer = self.journal._selected_writer
        attempts, refused = [], []

        @contextmanager
        def contended_writer(operation, approval, *, settlement=False):
            if operation != "tool_dispatch_marker":
                with writer(operation, approval, settlement=settlement) as phase:
                    yield phase
                return
            if not attempts:
                holder.enter_context(hold_writer())
            attempts.append(approval)
            try:
                with writer(operation, approval, settlement=settlement) as phase:
                    yield phase
            except ToolDispatchStorageBusy as error:
                self.assertIsInstance(error.__cause__, TransactionAdmissionBusy)
                refused.append(error)
                if len(refused) == refusals:
                    # The production journal can only retry after the native
                    # writer refused entry and confirmed its cleanup.
                    holder.close()
                raise

        with (
            ExitStack() as holder,
            patch.object(self.journal, "_selected_writer", contended_writer),
        ):
            result = self.invoke()
        self.assertEqual(len(refused), refusals)
        self.assertEqual(attempts, [self.approved, self.approved])
        succeeded = refusals == 1
        if succeeded:
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(self.release()[-1]["kind"], "success")
        else:
            self.assertEqual(
                result.observation.payload["diagnostic_code"], "local_storage_busy_before_dispatch"
            )
            self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
            self.assertEqual(self.release()[-1]["diagnostic_code"], "dispatch_not_started")
        with self.assertRaises(execution.ToolCustodyError):
            self.invoke()
        self.assertEqual(len(self.provider_calls), int(succeeded))
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            (record,) = reader.tool_invocations.list_for_run(self.parents["run_id"])
            self.assertEqual(record.dispatch is not None, succeeded)
            self.assertEqual(
                record.settlement["settlement"], result.observation.payload["settlement"]
            )
            expected_events = [TOOL_INVOCATION_RESERVED_EVENT, TOOL_INVOCATION_SETTLED_EVENT]
            if succeeded:
                expected_events.insert(1, TOOL_INVOCATION_DISPATCH_EVENT)
            invocation_id = record.reservation.payload["invocation_id"]
            self.assertEqual(
                [
                    event.event_type
                    for event in reader.events.list_events()
                    if event.event_type
                    in {
                        TOOL_INVOCATION_RESERVED_EVENT,
                        TOOL_INVOCATION_DISPATCH_EVENT,
                        TOOL_INVOCATION_SETTLED_EVENT,
                    }
                    and event.payload["invocation_id"] == invocation_id
                ],
                expected_events,
            )


class SelectedTypedContract(SelectedTypedFixture):
    def test_real_registered_read_settles_before_releasing_only_projected_fields(self):
        self.arrange()
        self.prepare_execution()
        result = self.invoke()
        self.assertIs(type(result.result), execution.ToolResultHandle)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(self.provider_calls), 1)

        request = self.provider_calls[0]
        self.assertEqual(request.caller_plugin_id, self.outer.payload["agent_provider_plugin_id"])
        self.assertNotEqual(request.caller_plugin_id, request.selected_provider_plugin_id)
        self.assertEqual(
            dict(request.payload), {"schema_version": 1, "document_id": "private-request-marker"}
        )
        self.assertEqual(self.tool_move().state, execution.MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["settlement"], "succeeded")
        exchange = self.release()
        self.assertEqual([entry["kind"] for entry in exchange], ["proposal", "success"])
        self.assertEqual(
            json.loads(exchange[-1]["canonical_json_content"]), {"text": execution.PRIVATE_TEXT}
        )
        self.assertNotIn(execution.PRIVATE_DIAGNOSTIC, repr(exchange))
        facts = repr([event.payload for event in self.event_rows()])
        for marker in (
            execution.PRIVATE_TEXT,
            execution.PRIVATE_DIAGNOSTIC,
            "private-request-marker",
        ):
            self.assertNotIn(marker, facts)
        with self.assertRaises(execution.ToolCustodyError):
            self.invoke()
        self.assertEqual(len(self.provider_calls), 1)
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
        self.assertEqual(len(self.move_rows()), 1)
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
        before = self.event_rows()
        # Seed the inconsistent projection outside the run's guarded write phase.
        with self.reopen().session() as session, session.transaction():
            for capability, risk, scope in self.authority_rows():
                session.scoped_permissions.grant(
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    authority_scope=scope.payload,
                    granted_by="fixture.operator",
                )
        with self.assertRaisesRegex(FunctionToolAdmissionError, "^tool_run_admission_unavailable$"):
            self.derive()
        self.assertEqual(self.event_rows(), before)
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
        before = self.event_rows()
        self.boundary_failure = True
        with self.assertRaisesRegex(FunctionToolAdmissionError, "^tool_run_admission_unavailable$"):
            self.derive()
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(self.provider_calls, [])

    def test_foreign_history_and_mixed_transaction_composition_cannot_construct_gate(self):
        self.arrange()
        history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(FunctionToolAdmissionError):
            self.new_gate(expected_history=history)
        with self.assertRaises(FunctionToolAdmissionError):
            self.new_gate(transactions=object())

    def test_foreign_scope_and_replaced_participants_cannot_check_authority(self):
        self.arrange()
        self.grant()
        with self.reopen().session() as other:
            with other.transaction() as foreign_scope:
                pass
            with (
                self.run_storage.write("foreign_scope") as phase,
                self.assertRaises(TransactionScopeError),
            ):
                self.gate.derive_requirements(phase=phase, scope=foreign_scope)
            with (
                self.assertRaises(TransactionScopeError),
                self.run_storage.write("replaced_participant") as phase,
                patch.object(phase.session, "scoped_permissions", other.scoped_permissions),
            ):
                self.gate.derive_requirements(phase=phase, scope=phase.scope)
        self.assertEqual(self.provider_calls, [])

    def test_expired_or_foreign_logical_phase_cannot_authorize(self):
        self.arrange()
        self.grant()
        with self.run_storage.write("old_phase") as expired:
            old_scope = expired.scope
        with self.run_storage.write("next_phase") as phase:
            with self.assertRaises(TransactionScopeError):
                self.gate.derive_requirements(phase=expired, scope=old_scope)
            foreign = type(self.run_storage)(self.provider, self.history)
            self.addCleanup(foreign.close)
            original = self.gate._storage
            try:
                self.gate._storage = foreign
                with self.assertRaises(TransactionScopeError):
                    self.gate.derive_requirements(phase=phase, scope=phase.scope)
            finally:
                self.gate._storage = original
        self.assertEqual(self.provider_calls, [])

    def test_history_is_rechecked_before_derivation(self):
        self.arrange()
        self.grant()
        self.gate._history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(FunctionToolAdmissionError):
            self.derive()
        self.assertEqual(self.provider_calls, [])

    def test_selected_model_session_rejects_legacy_connection_join(self):
        self.arrange()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_model_session_invalid"):
            self.gate.require_model_session(
                storage=self.run_storage,
                expected_history=self.history,
                connection=None,
                transactions=object(),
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
        self.behavior = "failed"
        result = self.invoke()
        self.assertIsNone(result.result)
        self.assertEqual(result.observation.payload["failure_kind"], "provider_failed")
        self.assertEqual(self.tool_move().state, execution.MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["effect_certainty"], "no_effect")
        self.assertEqual(self.parent_run().state, execution.RunState.RUNNING)
        exchange = self.release()
        self.assertEqual(exchange[-1]["kind"], "failure")
        self.assertEqual(exchange[-1]["recovery"], "continue")
        self.assertNotIn(execution.PRIVATE_DIAGNOSTIC, repr(exchange))

    def test_unclassified_reply_stays_unresolved_and_cannot_retry(self):
        self.arrange()
        self.prepare_execution()
        self.behavior = "unknown"
        with self.assertRaisesRegex(
            execution.ToolInvocationOutcomeUnknown, "^tool_invocation_outcome_unknown$"
        ):
            self.invoke()
        self.assertEqual(self.tool_move().state, execution.MoveState.RUNNING)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(self.parent_job().state, execution.JobState.RUNNING)
        with self.assertRaises(execution.LocalToolExecutionError):
            self.invoke()
        self.assertEqual(len(self.provider_calls), 1)

    def test_raw_exception_cannot_become_settlement_or_leak_private_diagnostic(self):
        self.arrange()
        self.prepare_execution()
        execution.LocalFunctionToolExecutionTests.test_raw_provider_exception_never_becomes_a_known_failed_observation(
            self
        )

    def test_confirmed_local_storage_refusal_reaches_receipt_worker_and_model(self):
        self.arrange()
        self.prepare_execution()
        writer = self.journal._selected_writer
        attempts = []

        def refused_marker(operation, approval, *, settlement=False):
            if operation == "tool_dispatch_marker":
                attempts.append(approval)
                raise ToolDispatchStorageBusy()
            return writer(operation, approval, settlement=settlement)

        with patch.object(self.journal, "_selected_writer", side_effect=refused_marker):
            result = self.invoke()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual(self.provider_calls, [])
        self.assertIsNone(self.record().dispatch)
        self.assertIsNone(result.result)
        for value in (result.observation.payload, self.record().settlement):
            self.assertEqual(value["diagnostic_code"], "local_storage_busy_before_dispatch")
            self.assertEqual(value["stage"], "dispatch")
            self.assertEqual(value["effect_certainty"], "no_effect")
            self.assertEqual(value["recovery"], "tool_disabled_for_run")
        frame = self.release()[-1]
        self.assertEqual(frame["diagnostic_code"], "dispatch_not_started")
        self.assertEqual(frame["stage"], "dispatch")
        self.assertEqual(frame["recovery"], "disable_tool")

    def test_unproven_busy_exception_does_not_claim_a_local_storage_refusal(self):
        self.arrange()
        self.prepare_execution()
        with patch.object(
            self.journal, "mark_dispatch_started", side_effect=ToolDispatchStorageBusy
        ):
            result = self.invoke()
        self.assertEqual(self.provider_calls, [])
        self.assertEqual(result.observation.payload["diagnostic_code"], "dispatch_not_started")
        self.assertEqual(result.observation.payload["stage"], "binding")

    def test_unconfirmed_writer_cleanup_preserves_the_unsettled_invocation(self):
        self.arrange()
        self.prepare_execution()
        with (
            patch.object(
                self.journal, "mark_dispatch_started", side_effect=TransactionOutcomeUnknownError
            ),
            self.assertRaises(execution.ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.provider_calls, [])
        self.assertIsNone(self.record().dispatch)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(self.tool_move().state, execution.MoveState.RUNNING)

    def test_lost_dispatch_acknowledgement_cannot_use_cached_absence(self):
        self.arrange()
        self.prepare_execution()
        mark = self.journal.mark_dispatch_started

        def lost_acknowledgement(seal, *, retry_storage_admission):
            with patch.object(
                self.journal, "_read_record", side_effect=RuntimeError(execution.PRIVATE_DIAGNOSTIC)
            ):
                return mark(seal, retry_storage_admission=retry_storage_admission)

        with (
            patch.object(self.journal, "mark_dispatch_started", side_effect=lost_acknowledgement),
            self.assertRaises(execution.ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.provider_calls, [])
        self.assertIsNotNone(self.record().dispatch)
        self.assertIsNone(self.record().settlement)
        self.assertEqual(self.tool_move().state, execution.MoveState.RUNNING)

    def test_lost_settlement_acknowledgement_keeps_canonical_truth_and_erases_staged_result(self):
        self.arrange()
        self.prepare_execution()
        settle = self.journal.settle

        def lost_acknowledgement(seal, **kwargs):
            with patch.object(
                self.journal, "_read_record", side_effect=RuntimeError(execution.PRIVATE_DIAGNOSTIC)
            ):
                return settle(seal, **kwargs)

        with (
            patch.object(self.journal, "settle", side_effect=lost_acknowledgement),
            self.assertRaisesRegex(
                execution.LocalToolSettlementUnavailable, "^local_tool_settlement_unavailable$"
            ),
        ):
            self.invoke()
        self.assertEqual(self.tool_move().state, execution.MoveState.COMPLETED)
        self.assertEqual(self.record().settlement["settlement"], "succeeded")
        self.assertFalse(self.custody._results)
        self.assertIsNone(self.custody._staged_result)
        self.assertEqual(len(self.provider_calls), 1)


class SQLiteTypedTests(SelectedTypedContract, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedTests(SelectedTypedContract, unittest.TestCase):
    setUp = journal_fixture.PostgreSQLJournalTests.setUp
    reopen = journal_fixture.PostgreSQLJournalTests.reopen
