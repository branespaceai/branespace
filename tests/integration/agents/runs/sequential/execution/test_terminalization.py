from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from threading import RLock
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    SequentialAgentPrelaunchFailureCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.delegation_integrity import (
    final_sequential_delegation_revision_is_consistent,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialTerminalIntegrityError,
    _require_model_child_identity,
    _require_move_metadata,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialTerminalCurrentnessUnavailable,
    SequentialWorkerTerminationEvidence,
    _mint_clean_sequential_worker_termination_proof,
    _mint_sequential_worker_launch_failure_proof,
    _require_currentness,
    _require_no_pending_computer_approval,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
    SequentialAgentRunTerminalizer,
    _closure_payload,
    _require_known_terminal_snapshot,
    _SequentialTerminalStructuralInvalid,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    clear_sequential_run_delegation_active_operation,
    close_sequential_run_delegation,
    expire_sequential_run_delegation_at_access,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.runs.sequential.execution.test_model_callback import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    _layout,
    _model_harness,
)
from tests.integration.agents.runs.sequential.execution.test_model_callback import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as MODEL_TRACE_EVENT_TYPE,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe
from tests.support.computer.resources.descriptors import _descriptor


class SequentialAgentTerminalizationTests(unittest.TestCase):
    def test_clean_worker_success_atomically_closes_the_aggregate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arranged = _arrange_clean_worker(Path(temporary))
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                terminalizer = _terminalizer(connection, _NoopTerminalFence())

                rejected = terminalizer.terminalize_success(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    lifecycle_owner=_Lifecycle(cancellation_revoked=False),
                    worker=arranged.worker,
                    provider_result=_DerivedProviderResult(arranged.provider_result.payload),
                    recorded_at="2026-08-01T12:00:03Z",
                )
                self.assertEqual(rejected.state, "unavailable")
                self.assertEqual(rejected.reason_code, "agent_result_invalid")

                result = terminalizer.terminalize_success(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    lifecycle_owner=_Lifecycle(cancellation_revoked=False),
                    worker=arranged.worker,
                    provider_result=arranged.provider_result,
                    recorded_at="2026-08-01T12:00:03Z",
                )

                store = SQLiteRuntimeStore(connection)
                delegation = SQLiteSequentialRunDelegationStore(connection).get(
                    arranged.claim.delegation.delegation_id
                )
                events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
                )
                self.assertEqual(result.state, "succeeded")
                self.assertEqual(
                    result.response["output"], arranged.provider_result.payload["output"]
                )
                self.assertIs(store.get_job(arranged.claim.job.id).state, JobState.COMPLETED)
                self.assertIs(store.get_run(arranged.claim.run.id).state, RunState.COMPLETED)
                self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
                self.assertIs(
                    delegation.terminal_reason,
                    SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                )
                self.assertEqual(len(events), 1)

    def test_only_one_final_known_move_may_have_suppressed_callback_delivery(self) -> None:
        record = _completed_record(sequence=1)
        cancelled = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=1,
            callback_return_count=0,
            records=(record,),
            poisoned=False,
            outcome_unknown=False,
            cancellation_revoked=True,
        )
        failed_after_suppression = replace(
            cancelled,
            poisoned=True,
            cancellation_revoked=False,
        )
        _require_known_terminal_snapshot(cancelled, cancellation=True)
        _require_known_terminal_snapshot(failed_after_suppression, cancellation=False)

        pre_t1_failure_after_completed_prefix = replace(
            failed_after_suppression,
            callback_attempt_count=2,
            callback_return_count=1,
        )
        _require_known_terminal_snapshot(
            pre_t1_failure_after_completed_prefix,
            cancellation=False,
        )

        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(
                replace(pre_t1_failure_after_completed_prefix, poisoned=False),
                cancellation=False,
            )

        assert record.terminal is not None
        failed_tail = replace(
            record,
            move=replace(record.move, state=MoveState.FAILED),
            terminal=replace(record.terminal, relation_id=None),
        )
        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(
                SequentialMoveLifecycleSnapshot(
                    callback_attempt_count=2,
                    callback_return_count=1,
                    records=(failed_tail,),
                    poisoned=True,
                    outcome_unknown=False,
                    cancellation_revoked=False,
                ),
                cancellation=False,
            )

        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(
                replace(failed_after_suppression, poisoned=False),
                cancellation=False,
            )
        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(
                SequentialMoveLifecycleSnapshot(
                    callback_attempt_count=2,
                    callback_return_count=0,
                    records=(record, _completed_record(sequence=2)),
                    poisoned=True,
                    outcome_unknown=False,
                    cancellation_revoked=False,
                ),
                cancellation=False,
            )

    def test_computer_move_must_be_completed_and_relational_before_outer_terminalization(
        self,
    ) -> None:
        completed = _completed_record(
            sequence=1,
            role=SequentialMoveRole.COMPUTER_EXECUTION,
        )
        _require_known_terminal_snapshot(
            SequentialMoveLifecycleSnapshot(
                callback_attempt_count=1,
                callback_return_count=1,
                records=(completed,),
                poisoned=False,
                outcome_unknown=False,
                cancellation_revoked=False,
            ),
            cancellation=False,
        )
        assert completed.terminal is not None
        failed = replace(
            completed,
            move=replace(completed.move, state=MoveState.FAILED),
            terminal=replace(completed.terminal, relation_id=None),
        )
        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(
                SequentialMoveLifecycleSnapshot(
                    callback_attempt_count=1,
                    callback_return_count=1,
                    records=(failed,),
                    poisoned=True,
                    outcome_unknown=False,
                    cancellation_revoked=False,
                ),
                cancellation=False,
            )

    def test_native_tool_failed_tail_maps_its_trace_without_becoming_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, claim = _arrange_initialized(Path(temporary))
        completed = _completed_record(
            sequence=1,
            role=SequentialMoveRole.IMAGE_GENERATION,
        )
        assert completed.terminal is not None
        failed = replace(
            completed,
            move=replace(completed.move, state=MoveState.FAILED),
            terminal=replace(completed.terminal, relation_id=None),
        )
        snapshot = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=1,
            callback_return_count=1,
            records=(failed,),
            poisoned=True,
            outcome_unknown=False,
            cancellation_revoked=False,
        )

        _require_known_terminal_snapshot(snapshot, cancellation=False)
        metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
        closure = _closure_payload(
            metadata=metadata,
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation=claim.delegation,
            snapshot=snapshot,
            terminal_kind="failed",
            reason_code="image_generation_failed",
            recorded_at="2026-08-01T12:00:03Z",
        )

        self.assertIsNone(closure["tail_terminal_event_id"])
        self.assertEqual(
            closure["tail_trace_event_id"],
            failed.terminal.terminal_event_ids[0],
        )
        self.assertIsNone(closure["tail_relation_id"])

        running = replace(
            failed,
            move=replace(failed.move, state=MoveState.RUNNING),
            terminal=None,
        )
        unknown = replace(
            snapshot,
            callback_return_count=0,
            records=(running,),
            outcome_unknown=True,
        )
        with self.assertRaises(_SequentialTerminalStructuralInvalid):
            _require_known_terminal_snapshot(unknown, cancellation=False)

    def test_expiry_then_revocation_then_cancellation_has_one_legal_revision_history(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, claim = _arrange_initialized(Path(temporary))
        expired = expire_sequential_run_delegation_at_access(
            claim.delegation,
            expected_revision=claim.delegation.revision,
            observed_at=claim.delegation.scope.expires_at,
        )
        revoked = revoke_sequential_run_delegation(
            expired,
            transitioned_at="2026-08-02T12:00:00Z",
        )
        closed = close_sequential_run_delegation(
            revoked,
            terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
            transitioned_at="2026-08-02T12:00:01Z",
        )

        self.assertEqual((expired.revision, revoked.revision, closed.revision), (2, 3, 4))
        self.assertTrue(
            final_sequential_delegation_revision_is_consistent(
                revoked,
                completed_computer_count=0,
            )
        )
        self.assertTrue(
            final_sequential_delegation_revision_is_consistent(
                closed,
                completed_computer_count=0,
            )
        )

    def test_exhausted_delegation_cannot_claim_an_extra_expiry_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, claim = _arrange_initialized(Path(temporary))
        completed_count = claim.delegation.scope.allowance_total
        cleared = claim.delegation
        for ordinal in range(1, completed_count + 1):
            operation_id = f"30000000-0000-4000-8000-{ordinal:012d}"
            reserved = reserve_sequential_run_delegation_operation(
                cleared,
                expected_revision=cleared.revision,
                operation_id=operation_id,
                transitioned_at="2026-08-01T12:01:00Z",
            )
            cleared = clear_sequential_run_delegation_active_operation(
                reserved,
                expected_revision=reserved.revision,
                operation_id=operation_id,
                transitioned_at="2026-08-01T12:01:00Z",
            )
        closed = close_sequential_run_delegation(
            cleared,
            terminal_reason=SequentialRunDelegationTerminalReason.RUN_COMPLETED,
            transitioned_at="2026-08-01T12:02:00Z",
        )

        expected_closed_revision = 2 + (2 * completed_count)
        self.assertEqual(closed.revision, expected_closed_revision)
        self.assertTrue(
            final_sequential_delegation_revision_is_consistent(
                closed,
                completed_computer_count=completed_count,
            )
        )
        self.assertFalse(
            final_sequential_delegation_revision_is_consistent(
                replace(closed, revision=expected_closed_revision + 1),
                completed_computer_count=completed_count,
            )
        )
        self.assertFalse(
            final_sequential_delegation_revision_is_consistent(
                replace(closed, allowance_reserved=0, next_allowance_ordinal=1),
                completed_computer_count=completed_count,
            )
        )

    def test_terminal_fence_requires_absence_of_nonterminal_computer_approval(
        self,
    ) -> None:
        run_id = "30000000-0000-4000-8000-000000000001"
        _require_no_pending_computer_approval(_ApprovalLookup(None), run_id=run_id)

        with self.assertRaises(SequentialTerminalIntegrityError):
            _require_no_pending_computer_approval(_ApprovalLookup(object()), run_id=run_id)
        with self.assertRaises(SequentialTerminalIntegrityError):
            _require_no_pending_computer_approval(
                _ApprovalLookup(error=RuntimeError("read failed")),
                run_id=run_id,
            )

    def test_launch_cleanup_is_recipe_bound_and_failure_closes_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home, recipe, claim = _arrange_initialized(root)
            with (
                patch.object(worker_module, "_seal_launch", side_effect=ValueError),
                self.assertRaises(AgentRunSequentialWorkerLaunchFailedError) as raised,
            ):
                launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            foreign_recipe = AgentRunSequentialWorkerLaunchRecipe(
                provider_id=recipe.provider_id,
                provider_plugin_id=recipe.provider_plugin_id,
                activated_manifest_digest=recipe.activated_manifest_digest,
                runtime_artifact_revision=recipe.runtime_artifact_revision,
                runtime_artifact_paths=recipe.runtime_artifact_paths,
                staged_module_name=recipe.staged_module_name,
                handler_name="substituted_handler",
            )
            with self.assertRaisesRegex(ValueError, "cleanup evidence"):
                _mint_sequential_worker_launch_failure_proof(
                    claim=claim,
                    recipe=foreign_recipe,
                    cleanup_evidence=raised.exception.cleanup_evidence,
                )
            proof = _mint_sequential_worker_launch_failure_proof(
                claim=claim,
                recipe=recipe,
                cleanup_evidence=raised.exception.cleanup_evidence,
            )
            with self.assertRaisesRegex(TypeError, "live process custody"):
                SequentialWorkerTerminationEvidence(
                    kind="launch_cleanup",
                    exact_pid=None,
                    worker_generation_id=None,
                    launch_nonce=None,
                    provider_id=recipe.provider_id,
                    provider_plugin_id=recipe.provider_plugin_id,
                    run_id=claim.run.id,
                    session_id=None,
                    binding_digest=claim.binding.digest,
                    authority_scope_digest=claim.authority_scope.digest,
                    normal_exit=False,
                    forced=False,
                    clean=False,
                    _seal=object(),
                )

            with closing(connect_existing_database(database_path(app_home))) as connection:
                result = _terminalizer(connection, _NoopTerminalFence()).terminalize_failure(
                    job_id=claim.job.id,
                    run_id=claim.run.id,
                    delegation_id=claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    lifecycle_owner=_Lifecycle(cancellation_revoked=False),
                    worker=proof,
                    reason_code="worker_launch_failed",
                    recorded_at="2026-08-01T12:00:03Z",
                )
                events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,)
                )
                self.assertEqual(result.state, "failed")
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].payload["reason_code"], "worker_launch_failed")
                self.assertIs(
                    SQLiteRuntimeStore(connection).get_job(claim.job.id).state,
                    JobState.FAILED,
                )

    def test_cancellation_revocation_custody_waits_and_cas_loser_never_signals(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arranged = _arrange_clean_worker(Path(temporary))
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                fence = _NoopCancellationFence()
                owner = _CancellationOwner(
                    host_generation_id=arranged.claim.binding.payload["host_generation_id"],
                    worker_session=arranged.worker_session,
                    runtime_evidence=arranged.runtime_evidence,
                    callbacks=arranged.callbacks,
                    effects_known=False,
                )
                transactions = SQLiteUnitOfWork(connection)
                coordinator = SequentialAgentRunCancellationCoordinator(
                    runtime_store=SQLiteRuntimeStore(connection),
                    delegations=SQLiteSequentialRunDelegationStore(
                        connection,
                        transactions=transactions,
                    ),
                    transactions=transactions,
                    fence=fence,
                    terminalizer=_terminalizer(connection, _NoopTerminalFence()),
                )

                begun = coordinator.cancel(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )
                self.assertEqual(begun.state, "cancellation_in_progress")
                self.assertEqual(begun.reason_code, "owner_continuation_required")
                self.assertIsNotNone(begun.revocation_custody)
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))
                owner.effects_known = True
                terminal = coordinator.finish_cancellation(begun.revocation_custody)
                self.assertEqual(terminal.state, "cancelled")
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))
                self.assertEqual(fence.invalidate_count, 1)
                closure = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,)
                )
                self.assertEqual(len(closure), 1)

                repeated = coordinator.cancel(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:05Z",
                    closed_at="2026-08-01T12:00:06Z",
                )
                self.assertEqual(repeated.state, "already_terminal")
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))

    def test_cancelled_readback_uses_the_pre_revocation_admission_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, claim = _arrange_initialized(Path(temporary))
            metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
            revoked = revoke_sequential_run_delegation(
                claim.delegation,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            closed = close_sequential_run_delegation(
                revoked,
                terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
                transitioned_at="2026-08-01T12:00:04Z",
            )
            for state in (MoveState.COMPLETED, MoveState.FAILED):
                move = Move(
                    id=str(uuid4()),
                    run_id=claim.run.id,
                    sequence=1,
                    move_type=SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                    state=state,
                    payload=_model_move_metadata(metadata, revision=1),
                    created_at="2026-08-01T12:00:02Z",
                    updated_at="2026-08-01T12:00:03Z",
                )
                self.assertEqual(
                    _require_move_metadata(move, metadata, closed)[
                        "delegation_revision_at_admission"
                    ],
                    1,
                )

    def test_model_child_facts_cannot_predate_the_outer_intent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _model_harness(Path(temporary)) as harness:
            harness.callback.invoke(layout=_layout(), generation={})
            events = harness.events.list_events_by_type(
                event_types=(
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    MODEL_TRACE_EVENT_TYPE,
                )
            )
            intent, started, terminal, trace = events
            started_payload = started.payload
            metadata = {
                "agent_provider_plugin_id": started.actor_id,
                "initiator": intent.payload["initiator"],
                "binding": {
                    "model_provider_id": started_payload["selected_provider_id"],
                    "model_provider_plugin_id": started_payload["selected_provider_plugin_id"],
                    "model_id": started_payload["selected_model_id"],
                    "model_authority_scope_digest": started_payload["authority_scope_digest"],
                },
            }
            _require_model_child_identity(
                started,
                terminal,
                trace,
                intent.payload,
                metadata,
                outer_intent_sequence=intent.sequence,
            )
            with self.assertRaisesRegex(
                SequentialTerminalIntegrityError,
                "out of order",
            ):
                _require_model_child_identity(
                    replace(started, sequence=intent.sequence - 1),
                    terminal,
                    trace,
                    intent.payload,
                    metadata,
                    outer_intent_sequence=intent.sequence,
                )

    def test_terminal_currentness_is_reason_and_launch_phase_exact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, claim = _arrange_initialized(Path(temporary))
            phase = SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION
            regular = object.__new__(SequentialAgentExecutionCurrentnessCustody)
            prelaunch = object.__new__(SequentialAgentPrelaunchFailureCurrentnessCustody)
            with patch.object(
                SequentialAgentExecutionCurrentnessCustody,
                "inspect_lifecycle_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            ):
                _require_currentness(
                    regular,
                    scope=None,
                    phase=phase,
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    terminal_kind="failed",
                    reason_code="binding_or_authority_changed",
                )
                _require_currentness(
                    regular,
                    scope=None,
                    phase=phase,
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    terminal_kind="cancelled",
                    reason_code="outer_authority_revoked",
                )
                with self.assertRaises(SequentialTerminalIntegrityError):
                    _require_currentness(
                        regular,
                        scope=None,
                        phase=phase,
                        job=claim.job,
                        run=claim.run,
                        delegation=claim.delegation,
                        terminal_kind="failed",
                        reason_code="worker_failed",
                    )
            with (
                patch.object(
                    SequentialAgentExecutionCurrentnessCustody,
                    "inspect_lifecycle_currentness",
                    return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                ),
                self.assertRaises(SequentialTerminalCurrentnessUnavailable),
            ):
                _require_currentness(
                    regular,
                    scope=None,
                    phase=phase,
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    terminal_kind="failed",
                    reason_code="worker_failed",
                )
            with patch.object(
                SequentialAgentPrelaunchFailureCurrentnessCustody,
                "inspect_worker_launch_failure_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENT,
            ):
                _require_currentness(
                    prelaunch,
                    scope=None,
                    phase=phase,
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    terminal_kind="failed",
                    reason_code="worker_launch_failed",
                )
                with self.assertRaises(SequentialTerminalIntegrityError):
                    _require_currentness(
                        prelaunch,
                        scope=None,
                        phase=phase,
                        job=claim.job,
                        run=claim.run,
                        delegation=claim.delegation,
                        terminal_kind="failed",
                        reason_code="worker_failed",
                    )


@dataclass(slots=True)
class _Arranged:
    app_home: Path
    claim: Any
    worker: Any
    worker_session: Any
    runtime_evidence: Any
    callbacks: Any
    provider_result: Any


class _DerivedProviderResult(AgentRunProviderResult):
    pass


def _completed_record(
    *,
    sequence: int,
    role: SequentialMoveRole = SequentialMoveRole.MODEL_INFERENCE,
) -> SequentialMoveRecord:
    move = Move(
        id=str(uuid4()),
        run_id="00000000-0000-4000-8000-000000000091",
        sequence=sequence,
        move_type=role.move_type,
        state=MoveState.COMPLETED,
        payload={},
        created_at="2026-08-01T12:00:00Z",
        updated_at="2026-08-01T12:00:01Z",
    )
    return SequentialMoveRecord(
        callback_ordinal=sequence,
        role=role,
        move=move,
        intent=SequentialMoveIntentEvidence(
            role=role,
            intent_event_id=str(uuid4()),
            supporting_event_ids=(
                (str(uuid4()),) if role is SequentialMoveRole.MODEL_INFERENCE else ()
            ),
        ),
        terminal=SequentialMoveTerminalEvidence(
            role=role,
            terminal_event_ids=(
                (str(uuid4()), str(uuid4()))
                if role is SequentialMoveRole.MODEL_INFERENCE
                else (str(uuid4()),)
            ),
            relation_id=str(uuid4()),
        ),
    )


def _arrange_initialized(root: Path) -> tuple[Path, AgentRunSequentialWorkerLaunchRecipe, Any]:
    app_home, recipe = stage_sequential_worker_recipe(
        root,
        {
            "sequential.py": (
                "def handle(request, context):\n"
                "    return {'schema_version': 1, 'output': "
                "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
            )
        },
    )
    ensure_home(app_home)
    initialize_database(app_home)
    payload = dict(_binding().payload)
    payload.update(
        {
            "agent_provider_id": recipe.provider_id,
            "agent_provider_plugin_id": recipe.provider_plugin_id,
            "agent_manifest_digest": recipe.activated_manifest_digest,
            "agent_runtime_artifact_revision": recipe.runtime_artifact_revision,
        }
    )
    initialized = _initialize(app_home, binding=SequentialAgentRunBinding(payload))
    assert initialized.custody is not None
    return app_home, recipe, initialized.custody.claim_for_worker_launch()


def _arrange_clean_worker(root: Path) -> _Arranged:
    app_home, recipe, claim = _arrange_initialized(root)
    session_id = str(uuid4())
    session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
    semantic_input = AgentRunSequentialWorkerSemanticInput(
        request={"schema_version": 1, "goal": [{"type": "text", "text": "goal"}]},
        provider_context={
            "schema_id": "agent.run.sequential.provider_context.v1",
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": claim.binding.digest,
            "memory_mode": "disabled",
            "plugin_settings": {
                "schema_id": "agent.run.sequential.worker_settings.v1",
                "schema_version": 1,
                "plugin_id": recipe.provider_plugin_id,
                "plugin_version": "1.0.0",
                "manifest_digest": recipe.activated_manifest_digest,
                "revision": None,
                "settings": {},
            },
            "computer_plan": _computer_plan(),
        },
        run_id=claim.run.id,
        session_id=session_id,
    )
    provider_result = session.execute(semantic_input=semantic_input, host_callbacks=object())
    session.close()
    callback_proof = _fixture_host_freeze_proof(
        run=claim.run,
        session_id=session_id,
        worker_generation_id=session.worker_generation_id,
        binding_digest=claim.binding.digest,
        authority_scope_digest=claim.authority_scope.digest,
    )
    worker = _mint_clean_sequential_worker_termination_proof(
        session=session,
        runtime_evidence=session.clean_termination_evidence,
        callbacks=callback_proof,
    )
    return _Arranged(
        app_home=app_home,
        claim=claim,
        worker=worker,
        worker_session=session,
        runtime_evidence=session.termination_evidence,
        callbacks=callback_proof,
        provider_result=provider_result,
    )


def _fixture_host_freeze_proof(
    *,
    run: Any,
    session_id: str,
    worker_generation_id: str,
    binding_digest: str,
    authority_scope_digest: str,
):
    host = object.__new__(SequentialAgentWorkerHostSession)
    for field_name, value in (
        ("_lock", RLock()),
        ("_frozen", True),
        ("_operation_active", None),
        ("_run", run),
        ("_session_id", session_id),
        ("_worker_generation_id", worker_generation_id),
        ("_binding_digest", binding_digest),
        ("_authority_scope_digest", authority_scope_digest),
    ):
        object.__setattr__(host, field_name, value)
    return _create_host_callbacks_freeze_proof(host_session=host)


def _computer_plan() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.computer_plan.v1",
        "schema_version": 1,
        "role_alias": "computer",
        "safe_resource_descriptor": _descriptor().payload,
        "approved_cwd": "/tmp",
        "approved_predicates": [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            }
        ],
        "allowance_total": 1,
        "delegation_expires_at": "2026-08-01T12:10:00Z",
        "principal_class": "current_user",
        "computer_output_flow_id": ("computer.output_to_agent_bound_model_and_local_operator.v1"),
        "mediated_callbacks_only": True,
        "agent_worker_containment": "none",
    }


def _terminalizer(connection: Any, fence: Any) -> SequentialAgentRunTerminalizer:
    transactions = SQLiteUnitOfWork(connection)
    runtime_store = SQLiteRuntimeStore(connection)
    events = SQLiteEventStore(connection)
    return SequentialAgentRunTerminalizer(
        runtime_store=runtime_store,
        runtime=RuntimeService(
            runtime=runtime_store,
            events=events,
            transactions=transactions,
        ),
        events=events,
        delegations=SQLiteSequentialRunDelegationStore(
            connection,
            transactions=transactions,
        ),
        transactions=transactions,
        fence=fence,
    )


class _ApprovalLookup:
    def __init__(self, value: object = None, *, error: Exception | None = None) -> None:
        self._value = value
        self._error = error

    def get_nonterminal_for_run(self, run_id: str) -> object:
        del run_id
        if self._error is not None:
            raise self._error
        return self._value


class _NoopTerminalFence:
    def require_terminalizable_in_current_transaction(self, **kwargs: Any) -> None:
        self.last_reason_code = kwargs["reason_code"]

    def require_terminal_readback(self, **kwargs: Any) -> None:
        self.last_reason_code = kwargs["reason_code"]


class _NoopCancellationFence:
    def __init__(self) -> None:
        self.invalidate_count = 0

    def require_cancellation_current_in_transaction(self, **kwargs: Any) -> None:
        del kwargs

    def invalidate_pending_computer_approval_in_transaction(
        self,
        **kwargs: Any,
    ) -> None:
        del kwargs
        self.invalidate_count += 1


class _Lifecycle:
    def __init__(self, *, cancellation_revoked: bool, poisoned: bool = False) -> None:
        self._snapshot = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=0,
            callback_return_count=0,
            records=(),
            poisoned=poisoned,
            outcome_unknown=False,
            cancellation_revoked=cancellation_revoked,
        )

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        return self._snapshot


class _CancellationOwner(_Lifecycle):
    def __init__(
        self,
        *,
        host_generation_id: str,
        worker_session: Any,
        runtime_evidence: object,
        callbacks: Any,
        effects_known: bool,
    ) -> None:
        super().__init__(cancellation_revoked=True)
        self.host_generation_id = host_generation_id
        self.worker_session = worker_session
        self.runtime_evidence = runtime_evidence
        self.callbacks = callbacks
        self.effects_known = effects_known
        self.revoke_count = 0
        self.terminate_count = 0
        self._lock = RLock()

    @contextmanager
    def cancellation_delivery_window(self):
        with self._lock:
            yield None

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None:
        del active_computer_operation_id
        self.revoke_count += 1

    def terminate_and_reap_worker(
        self,
        *,
        reason_code: str,
    ) -> object:
        self.assert_reason = reason_code
        self.terminate_count += 1
        return self.runtime_evidence

    def cancellation_freeze_proof(self):
        return self.callbacks

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        return False

    def relevant_effect_outcomes_are_known(self) -> bool:
        return self.effects_known


def _model_move_metadata(metadata: Any, *, revision: int) -> dict[str, Any]:
    binding = metadata["binding"]
    return {
        "schema_id": "agent.run.sequential.move_metadata.v1",
        "schema_version": 1,
        "invocation_id": metadata["invocation_id"],
        "agent_provider_id": metadata["agent_provider_id"],
        "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
        "execution_profile": metadata["execution_profile"],
        "binding_digest": metadata["binding_digest"],
        "authority_scope_schema_id": metadata["authority_scope_schema_id"],
        "authority_scope_digest": metadata["authority_scope_digest"],
        "delegation_id": metadata["delegation_id"],
        "delegation_scope_digest": metadata["delegation_scope_digest"],
        "delegation_revision_at_admission": revision,
        "move_role": "model_inference",
        "role_binding_digest": metadata["binding_digest"],
        "model_provider_id": binding["model_provider_id"],
        "model_provider_plugin_id": binding["model_provider_plugin_id"],
        "model_id": binding["model_id"],
        "model_authority_scope_digest": binding["model_authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }
