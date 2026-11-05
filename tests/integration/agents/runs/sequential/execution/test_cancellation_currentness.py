from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from dataclasses import replace as dataclass_replace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _exact_cancellation_t1_delegation,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle import (
    cancellation as cancellation_module,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation_integrity import (
    SequentialAgentRunCancellationIntegrityFence,
    SequentialCancellationCurrentnessUnavailable,
    SequentialCancellationIntegrityError,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions.sequential_operations import (
    SQLiteSequentialRunComputerExecutionStore,
)
from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
    list_shared_quarantining_physical_resource_lock_ids_excluding_exact_run_operation,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    build_sequential_run_computer_execution_intent,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.runs.sequential.computer import (
    test_operation_sqlite_projection as operation_projection,
)
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _currentness_harness,
)
from tests.support.agents.storage_inspection.runs import (
    _VOCABULARY,
    SQLiteSequentialInspectionSnapshotReader,
)

_WORKER_GENERATION_ID = "40000000-0000-4000-8000-000000000022"


class SequentialAgentCancellationCurrentnessTests(unittest.TestCase):
    def test_expired_active_operation_requires_exact_prior_t1_revision(self) -> None:
        case = operation_projection.SequentialRunComputerOperationSQLiteProjectionTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        fixture = case._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("c" * 64),
            identity=831,
        )
        recorded = case._record_run_intent(fixture)
        expired = expire_sequential_run_delegation_at_access(
            recorded.delegation,
            expected_revision=recorded.delegation.revision,
            observed_at=recorded.delegation.scope.expires_at,
        )

        self.assertEqual(
            _exact_cancellation_t1_delegation(
                current=expired,
                intent=recorded.intent,
                admission_revision=recorded.delegation.revision,
            ),
            recorded.delegation,
        )

        drifted = dataclass_replace(expired, revision=expired.revision + 1)
        for current, admission_revision in (
            (expired, recorded.delegation.revision - 1),
            (expired, recorded.delegation.revision + 1),
            (drifted, recorded.delegation.revision),
        ):
            with (
                self.subTest(
                    current_revision=current.revision,
                    admission_revision=admission_revision,
                ),
                self.assertRaises(ValueError),
            ):
                _exact_cancellation_t1_delegation(
                    current=current,
                    intent=recorded.intent,
                    admission_revision=admission_revision,
                )

    def test_expired_active_operation_fence_rejects_only_revision_drift(self) -> None:
        for admission_revision_drift in (0, 1):
            with (
                self.subTest(admission_revision_drift=admission_revision_drift),
                _currentness_harness(computer_allowance=2) as harness,
                closing(connect_existing_database(database_path(harness.app_home))) as connection,
            ):
                transactions = SQLiteUnitOfWork(connection)
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                expired = _record_expired_active_operation(
                    harness,
                    connection=connection,
                    transactions=transactions,
                    delegations=delegations,
                    admission_revision_drift=admission_revision_drift,
                )
                fence = SequentialAgentRunCancellationIntegrityFence(
                    transactions=transactions,
                    currentness=harness.custody,
                    approvals=SQLiteSequentialComputerOperationApprovalStore(
                        connection,
                        transactions=transactions,
                    ),
                )

                if admission_revision_drift:
                    with (
                        self.assertRaises(SequentialCancellationCurrentnessUnavailable),
                        _owned_cancellation_fence(harness) as (fence, scope),
                    ):
                        fence.require_cancellation_current_in_transaction(
                            scope=scope,
                            job=harness.claim.job,
                            run=harness.claim.run,
                            delegation=expired,
                            reason_code="operator_cancelled",
                        )
                else:
                    with _owned_cancellation_fence(harness) as (fence, scope):
                        fence.require_cancellation_current_in_transaction(
                            scope=scope,
                            job=harness.claim.job,
                            run=harness.claim.run,
                            delegation=expired,
                            reason_code="operator_cancelled",
                        )
                self.assertEqual(delegations.get(expired.delegation_id), expired)

    def test_active_operation_exclusion_is_exact_and_fails_closed(self) -> None:
        case = operation_projection.SequentialRunComputerOperationSQLiteProjectionTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        physical_lock_id = "sha256:" + ("d" * 64)
        fixture = case._initialize_sequential_fixture(
            physical_resource_lock_id=physical_lock_id,
            identity=832,
        )
        recorded = case._record_run_intent(fixture)
        exclude = list_shared_quarantining_physical_resource_lock_ids_excluding_exact_run_operation
        self.assertNotIn(
            physical_lock_id,
            exclude(case.connection, operation=recorded.operation),
        )

        foreign = dict(recorded.intent.payload)
        foreign["operation_id"] = operation_projection._uuid(832_100)
        case.events.append(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            actor_id="plugin.agent.example",
            source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
            payload=SequentialRunComputerExecutionIntent(foreign).payload,
        )
        self.assertIn(
            physical_lock_id,
            exclude(case.connection, operation=recorded.operation),
        )
        case.connection.execute(
            "UPDATE computer_execution_physical_resource_reservations "
            "SET reserved_at = ? WHERE operation_id = ?",
            ("2026-07-26T12:00:05Z", recorded.operation.operation_id),
        )
        with self.assertRaises(ComputerExecutionPersistenceError):
            exclude(case.connection, operation=recorded.operation)

    def test_exact_fence_is_reason_gated_transaction_bound_and_computer_aware(
        self,
    ) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(
                connection,
                transactions=transactions,
            )
            fence = SequentialAgentRunCancellationIntegrityFence(
                transactions=transactions,
                currentness=harness.custody,
                approvals=SQLiteSequentialComputerOperationApprovalStore(
                    connection,
                    transactions=transactions,
                ),
            )

            before = delegations.get(harness.claim.delegation.delegation_id)
            with _owned_cancellation_fence(harness) as (owned_fence, scope):
                owned_fence.require_cancellation_current_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )
                owned_fence.invalidate_pending_computer_approval_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    worker_generation_id=_WORKER_GENERATION_ID,
                    next_callback_ordinal=1,
                    reason="run_cancelled",
                    transitioned_at="2026-08-01T12:00:03Z",
                )
                self.assertEqual(
                    delegations.get(harness.claim.delegation.delegation_id),
                    before,
                )
            self.assertEqual(
                delegations.get(harness.claim.delegation.delegation_id),
                before,
            )

            with patch.object(
                SequentialAgentExecutionCurrentnessCustody,
                "inspect_lifecycle_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            ):
                with transactions.transaction() as scope:
                    fence.require_cancellation_current_in_transaction(
                        scope=scope,
                        job=harness.claim.job,
                        run=harness.claim.run,
                        delegation=harness.claim.delegation,
                        reason_code="outer_authority_revoked",
                    )
                with (
                    self.assertRaises(SequentialCancellationIntegrityError),
                    transactions.transaction() as scope,
                ):
                    fence.require_cancellation_current_in_transaction(
                        scope=scope,
                        job=harness.claim.job,
                        run=harness.claim.run,
                        delegation=harness.claim.delegation,
                        reason_code="host_shutdown",
                    )

            with (
                patch.object(
                    SequentialAgentExecutionCurrentnessCustody,
                    "inspect_lifecycle_currentness",
                    return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                ),
                self.assertRaises(SequentialCancellationCurrentnessUnavailable),
                transactions.transaction() as scope,
            ):
                fence.require_cancellation_current_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )

            with self.assertRaises(TransactionScopeError):
                fence.require_cancellation_current_in_transaction(
                    scope=TransactionScope(),
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    reason_code="operator_cancelled",
                )

            computer_active = reserve_sequential_run_delegation_operation(
                harness.claim.delegation,
                expected_revision=1,
                operation_id="20000000-0000-4000-8000-000000000001",
                transitioned_at="2026-08-01T12:00:03Z",
            )
            with transactions.transaction() as scope:
                fence.invalidate_pending_computer_approval_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=computer_active,
                    worker_generation_id=_WORKER_GENERATION_ID,
                    next_callback_ordinal=1,
                    reason="run_cancelled",
                    transitioned_at="2026-08-01T12:00:04Z",
                )
                self.assertEqual(
                    delegations.get(harness.claim.delegation.delegation_id),
                    before,
                )

    def test_pending_computer_approval_is_invalidated_before_revocation(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            approvals = SQLiteSequentialComputerOperationApprovalStore(
                connection,
                transactions=transactions,
            )
            prepared = _prepared_approval(harness)
            with transactions.transaction() as scope:
                approvals.create_prepared(scope=scope, approval=prepared)

            fence = SequentialAgentRunCancellationIntegrityFence(
                transactions=transactions,
                currentness=harness.custody,
                approvals=approvals,
            )
            expired = expire_sequential_run_delegation_at_access(
                harness.claim.delegation,
                expected_revision=harness.claim.delegation.revision,
                observed_at=harness.claim.delegation.scope.expires_at,
            )
            invalid_lineages = (
                {
                    "delegation": harness.claim.delegation,
                    "worker_generation_id": "40000000-0000-4000-8000-000000000099",
                    "next_callback_ordinal": 1,
                },
                {
                    "delegation": harness.claim.delegation,
                    "worker_generation_id": _WORKER_GENERATION_ID,
                    "next_callback_ordinal": 2,
                },
                {
                    "delegation": expired,
                    "worker_generation_id": _WORKER_GENERATION_ID,
                    "next_callback_ordinal": 1,
                },
            )
            for lineage in invalid_lineages:
                with (
                    self.subTest(lineage=lineage),
                    self.assertRaises(SequentialCancellationIntegrityError),
                    transactions.transaction() as scope,
                ):
                    fence.invalidate_pending_computer_approval_in_transaction(
                        scope=scope,
                        job=harness.claim.job,
                        run=harness.claim.run,
                        reason="run_cancelled",
                        transitioned_at="2026-08-01T12:01:01Z",
                        **lineage,
                    )
                self.assertEqual(approvals.get_by_id(prepared.approval_id), prepared)

            with transactions.transaction() as scope:
                fence.invalidate_pending_computer_approval_in_transaction(
                    scope=scope,
                    job=harness.claim.job,
                    run=harness.claim.run,
                    delegation=harness.claim.delegation,
                    worker_generation_id=_WORKER_GENERATION_ID,
                    next_callback_ordinal=1,
                    reason="run_cancelled",
                    transitioned_at="2026-08-01T12:01:01Z",
                )

            invalidated = approvals.get_by_id(prepared.approval_id)
            self.assertIsNotNone(invalidated)
            assert invalidated is not None
            self.assertIsNone(approvals.get_nonterminal_for_run(harness.claim.run.id))
            self.assertIs(
                invalidated.invalidation_code,
                SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED,
            )

    def test_fresh_inspection_validates_but_does_not_reconstruct_pending_approval(
        self,
    ) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            prepared = _prepared_approval(harness)
            with transactions.transaction() as scope:
                SQLiteSequentialComputerOperationApprovalStore(
                    connection,
                    transactions=transactions,
                ).create_prepared(scope=scope, approval=prepared)

            reader = SQLiteSequentialInspectionSnapshotReader(app_home=harness.app_home)
            durable_rows = SQLiteSequentialInspectionReader(
                database_path(harness.app_home),
                vocabulary=_VOCABULARY,
            ).read(
                job_id=harness.claim.job.id,
                after_sequence=0,
                page_limit=256,
            )
            self.assertIsNotNone(durable_rows)
            assert durable_rows is not None
            self.assertEqual(
                durable_rows.pending_computer_approval_id,
                prepared.approval_id,
            )
            self.assertEqual(durable_rows.pending_computer_approval_state, "prepared")

            snapshot = reader.read_sequential_inspection_snapshot(
                job_id=harness.claim.job.id,
                after_sequence=0,
                page_limit=256,
            )
            self.assertIsNotNone(snapshot)
            assert snapshot is not None
            self.assertIsNone(snapshot.pending_computer_approval_id)
            self.assertIsNone(snapshot.pending_computer_approval_state)

            result = SequentialAgentRunInspector(reader).inspect(
                job_id=harness.claim.job.id,
            )
            self.assertEqual(result.classification, "outcome_unknown")
            self.assertEqual(result.reason_code, "worker_custody_unproven")
            self.assertIsNotNone(result.record)
            assert result.record is not None
            self.assertIsNone(result.record["pending_computer_approval_id"])
            self.assertIsNone(result.record["pending_computer_approval_state"])

    def test_currentness_unavailable_rolls_back_as_outcome_unknown(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(
                connection,
                transactions=transactions,
            )
            fence = _UnavailableFence()
            owner = _CancellationOwner(host_generation_id=harness.custody.host_generation_id)
            with (
                patch.object(
                    cancellation_module,
                    "AgentRunSequentialWorkerBootstrapSession",
                    _WorkerSession,
                ),
                patch.object(
                    cancellation_module,
                    "SequentialAgentRunTerminalizer",
                    _Terminalizer,
                ),
            ):
                coordinator = SequentialAgentRunCancellationCoordinator(
                    runtime_store=SQLiteRuntimeStore(connection),
                    delegations=delegations,
                    transactions=transactions,
                    fence=fence,
                    terminalizer=_Terminalizer(),  # type: ignore[arg-type]
                )
                result = coordinator.begin_cancellation(
                    job_id=harness.claim.job.id,
                    run_id=harness.claim.run.id,
                    delegation_id=harness.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,  # type: ignore[arg-type]
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )

            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(fence.reason_code, "operator_cancelled")
            self.assertFalse(fence.invalidate_called)
            self.assertEqual(owner.signal_count, 0)
            self.assertEqual(
                delegations.get(harness.claim.delegation.delegation_id),
                harness.claim.delegation,
            )


class _WorkerSession:
    worker_generation_id = _WORKER_GENERATION_ID


class _Terminalizer:
    pass


class _UnavailableFence:
    def __init__(self) -> None:
        self.reason_code: str | None = None
        self.invalidate_called = False

    def require_cancellation_current_in_transaction(self, **values: object) -> None:
        reason_code = values.get("reason_code")
        self.reason_code = reason_code if type(reason_code) is str else None
        raise SequentialCancellationCurrentnessUnavailable

    def invalidate_pending_computer_approval_in_transaction(
        self,
        **_values: object,
    ) -> None:
        self.invalidate_called = True


class _CancellationOwner:
    def __init__(
        self,
        *,
        host_generation_id: str,
        prior_uncertainty: bool = False,
        effects_known: bool = True,
    ) -> None:
        self.host_generation_id = host_generation_id
        self.worker_session = _WorkerSession()
        self.signal_count = 0
        self.prior_uncertainty = prior_uncertainty
        self.effects_known = effects_known

    @contextmanager
    def cancellation_delivery_window(self):
        yield None

    def freeze(self) -> object:
        return object()

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None:
        del active_computer_operation_id
        self.signal_count += 1

    def terminate_and_reap_worker(self, *, reason_code: str) -> object:
        del reason_code
        self.signal_count += 1
        return object()

    def cancellation_freeze_proof(self) -> None:
        return None

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        return self.prior_uncertainty

    def relevant_effect_outcomes_are_known(self) -> bool:
        return self.effects_known


def _record_expired_active_operation(
    harness,
    *,
    connection,
    transactions: SQLiteUnitOfWork,
    delegations: SQLiteSequentialRunDelegationStore,
    admission_revision_drift: int,
):
    current = harness.claim.delegation
    binding = harness.claim.binding.payload
    authority = harness.claim.authority_scope.payload
    computer = harness.claim.binding.computer_binding
    operation_id = "40000000-0000-4000-8000-000000000030"
    recorded_at = "2026-08-01T12:00:03Z"
    reserved = reserve_sequential_run_delegation_operation(
        current,
        expected_revision=current.revision,
        operation_id=operation_id,
        transitioned_at=recorded_at,
    )
    metadata = AgentRunSequentialMoveMetadata(
        {
            "schema_id": "agent.run.sequential.move_metadata.v1",
            "schema_version": 1,
            "invocation_id": current.scope.invocation_id,
            "agent_provider_id": binding["agent_provider_id"],
            "agent_provider_plugin_id": binding["agent_provider_plugin_id"],
            "execution_profile": binding["execution_profile"],
            "binding_digest": harness.claim.binding.digest,
            "authority_scope_schema_id": authority["schema_id"],
            "authority_scope_digest": harness.claim.authority_scope.digest,
            "delegation_id": current.delegation_id,
            "delegation_scope_digest": current.delegation_scope_digest,
            "delegation_revision_at_admission": (reserved.revision + admission_revision_drift),
            "move_role": "computer_execution",
            "role_binding_digest": harness.claim.binding.computer_binding_digest,
            "computer_provider_id": computer["provider_id"],
            "computer_provider_plugin_id": computer["provider_plugin_id"],
            "resource_reference": computer["resource_reference"],
            "allowance_ordinal": reserved.allowance_reserved,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    ).payload
    request = ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "expired-lineage"],
            "cwd": "/tmp",
        },
        contract_id=computer["contract_id"],
    )
    request_commitment = sequential_run_computer_operation_request_commitment(
        challenge_token="AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
        operation_id=operation_id,
        delegation_id=current.delegation_id,
        allowance_ordinal=reserved.allowance_reserved,
        request=request,
    )
    events = SQLiteEventStore(connection)
    operations = SQLiteSequentialRunComputerExecutionStore(
        connection,
        transactions=transactions,
    )
    runtime = RuntimeService(
        runtime=SQLiteRuntimeStore(connection),
        events=events,
        transactions=transactions,
    )
    with transactions.transaction() as scope:
        move = runtime.create_move_in_current_transaction(
            scope=scope,
            run_id=current.scope.run_id,
            move_type="agent.run.computer_execution.v1",
            payload=metadata,
            actor_id=binding["agent_provider_plugin_id"],
        )
        move = runtime.transition_move_in_current_transaction(
            scope=scope,
            move_id=move.id,
            state=MoveState.RUNNING,
            actor_id=binding["agent_provider_plugin_id"],
        )
        persisted = delegations.compare_and_set(
            scope=scope,
            expected_revision=current.revision,
            expected_state=current.state,
            replacement=reserved,
        )
        if persisted != reserved:
            raise AssertionError("computer T1 delegation did not persist exactly")
        intent = build_sequential_run_computer_execution_intent(
            delegation=reserved,
            operation_id=operation_id,
            invocation_id=current.scope.invocation_id,
            job_id=current.scope.job_id,
            run_id=current.scope.run_id,
            move_id=move.id,
            move_sequence=move.sequence,
            agent_binding_digest=harness.claim.binding.digest,
            binding=computer,
            policy=harness.computer_resource.policy,
            limits=harness.computer_resource.limits,
            operation_request_commitment=request_commitment,
            recorded_at=recorded_at,
        )
        event = events.append(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            actor_id=binding["agent_provider_plugin_id"],
            source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
            payload=intent.payload,
        )
        operation = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=event.id,
        )
        if operations.create_intent_operation(scope=scope, operation=operation) != operation:
            raise AssertionError("computer T1 operation did not persist exactly")

    expired = expire_sequential_run_delegation_at_access(
        reserved,
        expected_revision=reserved.revision,
        observed_at=reserved.scope.expires_at,
    )
    with transactions.transaction() as scope:
        persisted_expired = delegations.compare_and_set(
            scope=scope,
            expected_revision=reserved.revision,
            expected_state=SequentialRunDelegationState.ACTIVE,
            replacement=expired,
        )
    if persisted_expired != expired:
        raise AssertionError("computer delegation expiry did not persist exactly")
    return expired


def _prepared_approval(harness):
    delegation = harness.claim.delegation
    computer = harness.claim.binding.computer_binding
    challenge_token = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    operation_id = "40000000-0000-4000-8000-000000000020"
    request = ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"],
            "cwd": "/tmp",
        },
        contract_id=computer["contract_id"],
    )
    plan = build_sequential_computer_operation_approval_plan(
        delegation=delegation,
        approval_id="40000000-0000-4000-8000-000000000021",
        worker_generation_id=_WORKER_GENERATION_ID,
        callback_ordinal=1,
        predicate_ordinal=1,
        operation_id=operation_id,
        operation_request_commitment=sequential_run_computer_operation_request_commitment(
            challenge_token=challenge_token,
            operation_id=operation_id,
            delegation_id=delegation.delegation_id,
            allowance_ordinal=delegation.next_allowance_ordinal,
            request=request,
        ),
        resource_reference=computer["resource_reference"],
        presenter_session_id=None,
        presenter_nonce="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        issued_at="2026-08-01T12:01:00Z",
        request=request,
    )
    packet = build_sequential_computer_operation_approval_packet(
        plan,
        challenge_token=challenge_token,
    )
    return new_prepared_sequential_computer_operation_approval(
        packet,
        challenge_token=challenge_token,
        delegation=delegation,
    )


if __name__ == "__main__":
    unittest.main()


@contextmanager
def _owned_cancellation_fence(harness):
    with (
        closing(RunStorage(harness.claim._storage_provider, harness.claim._history)) as storage,
        storage.write("fixture.cancellation") as phase,
    ):
        yield SequentialAgentRunCancellationIntegrityFence(
            transactions=phase.session.transactions, currentness=harness.custody,
            approvals=phase.session.sequential_computer_approvals, storage_phase=phase,
        ), phase.scope
