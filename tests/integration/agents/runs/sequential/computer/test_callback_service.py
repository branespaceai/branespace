from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Lock, Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    LocalSequentialComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackIdentity,
    SequentialComputerCallbackPersistence,
    SequentialComputerCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.facts import (
    SequentialComputerMoveFacts,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.ledger import (
    SequentialComputerFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.computer import (
    _compose_sequential_computer_callback,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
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
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
    read_computer_delegation_policy,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    sequential_computer_operation_approval_expires_at,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    computer_delegation_policy_from_value,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.substrate.home import sqlite_session

_PRIVATE_ARGUMENT = "direct-computer-private-argument-26453761"


class _BoundaryClock:
    def __init__(self, value: str) -> None:
        self._value = value
        self._lock = Lock()

    def advance(self, value: str) -> None:
        with self._lock:
            self._value = value

    def __call__(self) -> str:
        with self._lock:
            return self._value


@contextmanager
def _write_lock_boundary(
    *,
    transactions: SQLiteUnitOfWork,
    database: Path,
    target_transaction: int,
    clock: _BoundaryClock,
    boundary_time: str,
    boundary_action: Callable | None = None,
):
    original_transaction = transactions.transaction
    transaction_count = 0
    errors: list[BaseException] = []

    @contextmanager
    def boundary_transaction():
        nonlocal transaction_count
        transaction_count += 1
        holder: Thread | None = None
        if transaction_count == target_transaction:
            held = ThreadEvent()
            attempted = ThreadEvent()

            def hold_write_slot() -> None:
                connection = connect_existing_database(database)
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    held.set()
                    if not attempted.wait(10.0):
                        raise AssertionError("computer T1 lock attempt timed out")
                    if boundary_action is not None:
                        boundary_action(connection)
                    clock.advance(boundary_time)
                    connection.execute("COMMIT")
                except BaseException as exc:
                    errors.append(exc)
                    held.set()
                finally:
                    connection.close()

            holder = Thread(target=hold_write_slot)
            holder.start()
            if not held.wait(10.0):
                raise AssertionError("computer T1 lock acquisition timed out")
            if errors:
                raise errors[0]
            attempted.set()
        try:
            with original_transaction() as scope:
                yield scope
        finally:
            if holder is not None:
                holder.join(10.0)
                if holder.is_alive():
                    raise AssertionError("computer T1 lock holder did not finish")
                if errors:
                    raise errors[0]

    transactions.transaction = boundary_transaction  # type: ignore[method-assign]
    try:
        yield
    finally:
        transactions.transaction = original_transaction  # type: ignore[method-assign]


class _LogicalComputerPredicate:
    def __init__(self, storage, claim):
        self.storage, self.claim = storage, claim
        self.phases = []

    def require_callback_admission_in_current_transaction(
        self, *, scope, role, callback_ordinal, storage_phase
    ):
        self.storage.require_phase(storage_phase, scope=scope)
        self.phases.append(storage_phase)
        current = storage_phase.session.sequential_delegations.get(self.claim.delegation.delegation_id)
        if current != self.claim.delegation or callback_ordinal != 1:
            raise RuntimeError("fixture callback delegation changed")
        return current.revision + 1

    def callback_delivery_is_current(self, *, role, callback_ordinal, move_id, storage_phase):
        self.storage.require_phase(storage_phase, scope=None)
        self.phases.append(storage_phase)
        move = storage_phase.session.runtime.get_move(move_id)
        return move is not None and move.state is MoveState.COMPLETED and move.sequence == callback_ordinal


class SequentialComputerCallbackServiceIntegrationTests(unittest.TestCase):
    def test_known_launch_failure_is_one_completed_move_and_deferred_delivery(self) -> None:
        self._assert_known_launch_failure()

    def test_policy_tightening_after_t1_preserves_the_admitted_effects_settlement(self):
        self._assert_known_launch_failure(tighten_policy_after_admission=True)

    def test_logical_phases_close_before_effect_and_deferred_delivery(self):
        self._assert_known_launch_failure(logical=True)

    def _assert_known_launch_failure(self, *, tighten_policy_after_admission=False, logical=False):
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=(
                    "def handle(request, context):\n"
                    "    return {'schema_version': 1, 'output': []}\n"
                ),
            ) as arranged,
        ):
            prepared = arranged.custody._claim_execution()
            claim = prepared.session
            metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
            binding = claim.binding.payload
            computer_plan = AgentRunSequentialComputerPlan(
                prepared.semantic_input.provider_context["computer_plan"]
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                runtime_store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                relations = SQLiteRelationStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                operations = SQLiteSequentialRunComputerExecutionStore(
                    connection,
                    transactions=transactions,
                )
                approvals = SQLiteSequentialComputerOperationApprovalStore(
                    connection,
                    transactions=transactions,
                )
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                branes = BraneRegistryService(
                    branes=SQLiteBraneStore(connection),
                    relations=relations,
                    events=events,
                    transactions=transactions,
                )
                logical_storage = None
                if logical:
                    from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                        RunStorage,
                    )

                    reader = claim._storage_provider.preparation_reader()
                    try:
                        history = reader.observe_current().history
                    finally:
                        reader.close()
                    logical_storage = RunStorage(claim._storage_provider, history)
                    self.addCleanup(logical_storage.close)
                    predicate = _LogicalComputerPredicate(logical_storage, claim)
                    lifecycle = SequentialAgentMoveLifecycleOwner(
                        job=claim.job, run=claim.run,
                        actor_id=metadata["agent_provider_plugin_id"],
                        storage=logical_storage, session=predicate,
                    )
                else:
                    predicate = claim.bind_move_session_predicate(
                        currentness=prepared.currentness,
                        storage=sqlite_session(connection, transactions),
                    )
                    lifecycle = SequentialAgentMoveLifecycleOwner(
                        job=claim.job,
                        run=claim.run,
                        actor_id=metadata["agent_provider_plugin_id"],
                        runtime_store=runtime_store,
                        runtime=runtime,
                        transactions=transactions,
                        session=predicate,
                    )
                callback = SequentialAgentComputerCallback(
                    identity=SequentialComputerCallbackIdentity(
                        invocation_id=metadata["invocation_id"],
                        job_id=claim.job.id,
                        run_id=claim.run.id,
                        agent_provider_id=binding["agent_provider_id"],
                        agent_provider_plugin_id=binding["agent_provider_plugin_id"],
                        binding_digest=claim.binding.digest,
                        authority_scope_schema_id=claim.authority_scope.payload["schema_id"],
                        authority_scope_digest=claim.authority_scope.digest,
                        delegation_id=claim.delegation.delegation_id,
                        delegation_scope_digest=(claim.delegation.delegation_scope_digest),
                        computer_binding_digest=claim.binding.computer_binding_digest,
                        worker_generation_id=prepared.worker.worker_generation_id,
                        computer_plan=computer_plan,
                    ),
                    currentness=prepared.currentness,
                    persistence=SequentialComputerCallbackPersistence(storage=logical_storage)
                    if logical else SequentialComputerCallbackPersistence(
                        transactions=transactions,
                        delegations=delegations,
                        approvals=approvals,
                        operations=operations,
                        read_policy=lambda scope: (
                            read_computer_delegation_policy(connection).policy
                        ),
                        ledger=SequentialComputerFactLedgerAdapter(
                            transactions=transactions,
                            events=events,
                            relation_writer=branes,
                            relation_store=relations,
                        ),
                    ),
                    lifecycle=lifecycle,
                    process_gates=prepared.computer_process_gates,
                )

                execute_effect = SequentialComputerMoveFacts.execute_effect

                def execute_after_policy_change(facts, **values):
                    if logical:
                        self.assertIsNone(logical_storage._phase)
                        self.assertEqual(claim._storage_provider.connection_owner.state().active, 0)
                    if tighten_policy_after_admission:
                        self.assertTrue(facts.t1_confirmed)
                        self.assertFalse(connection.in_transaction)
                        SQLiteComputerDelegationPolicyStore(connection).replace_policy(
                            expected_revision=None,
                            policy=ComputerDelegationPolicy(maximum_delegation_lifetime_seconds=1),
                        )
                    return execute_effect(facts, **values)

                with patch.object(
                    SequentialComputerMoveFacts, "execute_effect", execute_after_policy_change
                ):
                    deferred = callback.invoke(
                        {
                            "schema_version": 1,
                            "executable": "/bin/printf",
                            "arguments": ["%s", _PRIVATE_ARGUMENT],
                            "cwd": "/tmp",
                        }
                    )
                if logical:
                    self.assertEqual(claim._storage_provider.connection_owner.state().active, 0)
                    def delivered_without_lease(_value):
                        self.assertIsNone(logical_storage._phase)
                        self.assertEqual(claim._storage_provider.connection_owner.state().active, 0)
                    deferred.observe_delivery(delivered_without_lease)
                delivered = to_json_compatible(deferred.materialize_for_callback_delivery())
                with self.assertRaisesRegex(RuntimeError, "unavailable"):
                    deferred.materialize_for_callback_delivery()

                move = callback.terminal_move
                self.assertIsNotNone(move)
                assert move is not None
                self.assertIs(move.state, MoveState.COMPLETED)
                self.assertEqual(move.move_type, "agent.run.computer_execution.v1")
                self.assertEqual(
                    delivered,
                    {
                        "schema_id": "agent.run.sequential.computer_callback_result.v1",
                        "schema_version": 1,
                        "allowance_ordinal": 1,
                        "allowance_remaining": 0,
                        "delegation_state": "exhausted",
                        "response": {
                            "schema_version": 1,
                            "outcome": "launch_failed",
                        },
                    },
                )
                current = delegations.get(claim.delegation.delegation_id)
                self.assertIsNotNone(current)
                assert current is not None
                self.assertIs(current.state, SequentialRunDelegationState.EXHAUSTED)
                self.assertEqual(current.allowance_reserved, 1)
                self.assertEqual(current.next_allowance_ordinal, 2)
                self.assertIsNone(current.active_operation_id)
                operation_rows = connection.execute(
                    """
                    SELECT state, provider_outcome, allowance_ordinal
                    FROM agent_run_sequential_computer_operations
                    WHERE run_id = ?
                    """,
                    (claim.run.id,),
                ).fetchall()
                self.assertEqual(
                    [tuple(row) for row in operation_rows],
                    [("terminal_recorded", "launch_failed", 1)],
                )
                self.assertNotIn(_PRIVATE_ARGUMENT, "\n".join(connection.iterdump()))
                callback.freeze()

    def test_run_delegated_t1_uses_host_time_after_write_lock_wait(self) -> None:
        self._assert_t1_lock_boundary(
            approval_requirement="run_delegated",
            expected_reason="protocol_invalid",
            expected_failure="computer_delegation_expired",
        )

    def test_per_operation_t1_uses_host_time_after_write_lock_wait(self) -> None:
        self._assert_t1_lock_boundary(
            approval_requirement="per_operation",
            expected_reason="unavailable",
            expected_failure="computer_operation_approval_expired",
        )

    def test_tightened_policy_after_preparation_is_rechecked_under_the_t1_write_lock(self):
        self._assert_t1_lock_boundary(
            approval_requirement="run_delegated",
            expected_reason="unavailable",
            expected_failure="binding_or_authority_changed",
            tighten_policy=True,
        )

    def _assert_t1_lock_boundary(
        self,
        *,
        approval_requirement: str,
        expected_reason: str,
        expected_failure: str,
        tighten_policy: bool = False,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=(
                    "def handle(request, context):\n"
                    "    return {'schema_version': 1, 'output': []}\n"
                ),
                computer_approval_requirement=approval_requirement,
                computer_allowance=2 if tighten_policy else 1,
                delegation_lifetime_seconds=(
                    600 if approval_requirement == "per_operation" else 300
                ),
            ) as arranged,
        ):
            prepared = arranged.custody._claim_execution()
            claim = prepared.session
            metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
            initial_time = claim.delegation.state_changed_at
            boundary_time = (
                initial_time
                if tighten_policy
                else claim.delegation.scope.expires_at
                if approval_requirement == "run_delegated"
                else sequential_computer_operation_approval_expires_at(
                    issued_at=initial_time,
                    delegation_expires_at=claim.delegation.scope.expires_at,
                )
            )
            clock = _BoundaryClock(initial_time)
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                runtime_store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                relations = SQLiteRelationStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                branes = BraneRegistryService(
                    branes=SQLiteBraneStore(connection),
                    relations=relations,
                    events=events,
                    transactions=transactions,
                )
                predicate = claim.bind_move_session_predicate(
                    currentness=prepared.currentness,
                    storage=sqlite_session(connection, transactions),
                )
                lifecycle = SequentialAgentMoveLifecycleOwner(
                    job=claim.job,
                    run=claim.run,
                    actor_id=metadata["agent_provider_plugin_id"],
                    runtime_store=runtime_store,
                    runtime=runtime,
                    transactions=transactions,
                    session=predicate,
                )
                with predicate._storage.read_snapshot():
                    history = predicate._storage.history.current()
                computer = _compose_sequential_computer_callback(
                    prepared=prepared,
                    metadata=metadata,
                    transactions=predicate._storage.transactions,
                    delegations=predicate._storage.sequential_delegations,
                    lifecycle=lifecycle,
                    events=predicate._storage.events,
                    relations=predicate._storage.relations,
                    branes=branes,
                    storage=predicate._storage,
                    expected_history=history,
                )
                callback = computer.callback
                callback._timestamp_now = clock
                assert callback._approval_ceremony is not None
                callback._approval_ceremony._timestamp_now = clock
                target_transaction = 1 if approval_requirement == "run_delegated" else 3
                provider_effect_calls = 0

                def replace_policy(connection):
                    store = SQLiteComputerDelegationPolicyStore(connection)
                    current = read_computer_delegation_policy(connection)
                    store.replace_in_transaction(
                        expected_revision=current.revision,
                        value=ComputerDelegationPolicy(
                            maximum_computer_allowance=1,
                            maximum_delegation_lifetime_seconds=1800,
                        ).value(),
                        require_valid_current=computer_delegation_policy_from_value,
                    )

                def reject_provider_effect(*_args, **_kwargs):
                    nonlocal provider_effect_calls
                    provider_effect_calls += 1
                    raise AssertionError("expired computer T1 dispatched a provider effect")

                with (
                    _write_lock_boundary(
                        transactions=transactions,
                        database=database_path(arranged.app_home),
                        target_transaction=target_transaction,
                        clock=clock,
                        boundary_time=boundary_time,
                        boundary_action=replace_policy if tighten_policy else None,
                    ),
                    patch.object(
                        LocalSequentialComputerOperationApprovalPresenter,
                        "present",
                        return_value=True,
                    ),
                    patch.object(
                        SequentialComputerMoveFacts,
                        "execute_effect",
                        new=reject_provider_effect,
                    ),
                    self.assertRaises(SequentialComputerCallbackUnavailable) as raised,
                ):
                    callback.invoke(
                        {
                            "schema_version": 1,
                            "executable": "/bin/printf",
                            "arguments": ["%s", "must-not-dispatch"],
                            "cwd": "/tmp",
                        },
                        callback_ordinal=(1 if approval_requirement == "per_operation" else None),
                    )

                self.assertEqual(
                    (raised.exception.reason_code, raised.exception.failure_code),
                    (expected_reason, expected_failure),
                )
                self.assertEqual(provider_effect_calls, 0)
                counts = connection.execute(
                    """
                    SELECT
                      (SELECT COUNT(*) FROM moves WHERE run_id = ?),
                      (SELECT COUNT(*)
                       FROM agent_run_sequential_computer_operations
                       WHERE run_id = ?),
                      (SELECT COUNT(*)
                       FROM computer_execution_physical_resource_reservations),
                      (SELECT COUNT(*) FROM events
                       WHERE event_type = ?)
                    """,
                    (
                        claim.run.id,
                        claim.run.id,
                        "kernel.computer.execution.run_delegated.intent_recorded",
                    ),
                ).fetchone()
                self.assertEqual(tuple(counts), (0, 0, 0, 0))
                delegation = delegations.get(claim.delegation.delegation_id)
                self.assertIsNotNone(delegation)
                assert delegation is not None
                self.assertEqual(delegation.allowance_reserved, 0)
                self.assertIsNone(delegation.active_operation_id)
                if tighten_policy:
                    self.assertIs(delegation.state, SequentialRunDelegationState.ACTIVE)
                    self.assertEqual(delegation.scope.payload["allowance_total"], 2)
                    self.assertIsNone(computer.approvals.get_nonterminal_for_run(claim.run.id))
                elif approval_requirement == "run_delegated":
                    self.assertIs(delegation.state, SequentialRunDelegationState.EXPIRED)
                    self.assertIsNone(computer.approvals.get_nonterminal_for_run(claim.run.id))
                else:
                    self.assertIs(delegation.state, SequentialRunDelegationState.ACTIVE)
                    approval = connection.execute(
                        """
                        SELECT state, invalidation_code
                        FROM agent_run_sequential_computer_operation_approvals
                        WHERE run_id = ?
                        """,
                        (claim.run.id,),
                    ).fetchone()
                    self.assertEqual(tuple(approval), ("expired", None))


if __name__ == "__main__":
    unittest.main()
