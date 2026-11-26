from __future__ import annotations

import copy
import pickle
import tempfile
import threading
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    diagnostics,
)
from branespace.app.services.agents.runs.sequential.preparation.session.callback_predicate import (
    InitializedSequentialAgentSessionPredicate,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
    InitializedSequentialAgentSessionCustody,
    SequentialRunDelegationScopeSeed,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    close_sequential_run_delegation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
    seal_sequential_run_computer_policy,
    sequential_run_computer_limits_from_direct,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    COMPUTER_POSIX_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_DIGEST,
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.governance.computer_delegation_policy import ComputerDelegationPolicy
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_DIGEST_7 = "sha256:" + ("7" * 64)
_DIGEST_8 = "sha256:" + ("8" * 64)
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)


class SequentialAgentSessionInitializationTests(unittest.TestCase):
    def test_callback_admission_requires_the_exact_run_phase_owner(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
            claim = initialized.custody.claim_for_worker_launch()
            owner = RunStorage(provider, claim._history)
            foreign = RunStorage(provider, claim._history)
            resources.callback(owner.close)
            resources.callback(foreign.close)
            predicate = claim.bind_move_session_predicate(
                currentness=_ExactCurrentness(claim),
                storage=owner,
            )
            with (
                foreign.write("fixture.foreign_phase") as phase,
                self.assertRaisesRegex(TransactionScopeError, "another owner"),
            ):
                predicate.require_callback_admission_in_current_transaction(
                    scope=phase.scope,
                    storage_phase=phase,
                    role=SequentialMoveRole.MODEL_INFERENCE,
                    callback_ordinal=1,
                )
            with owner.write("fixture.owned_phase") as phase:
                self.assertEqual(
                    predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    ),
                    1,
                )

    def test_fixture_claim_uses_callers_provider_until_owner_closes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with select_core_storage(app_home) as selected:
                provider = selected.conversation_storage()
                initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
                self.assertIsNotNone(initialized.custody)
                claim = initialized.custody.claim_for_worker_launch()
                self.assertIs(claim._storage_provider, provider)
                with (
                    claim._storage_provider.session(readonly=True) as session,
                    session.read_snapshot(),
                ):
                    self.assertEqual(session.runtime.get_job(claim.job.id), claim.job)
            with (
                self.assertRaises(CoreStorageUnavailable),
                claim._storage_provider.session(readonly=True),
            ):
                self.fail("Retired fixture owner admitted another session.")

    def test_fixture_initialization_refuses_missing_provider(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with self.assertRaisesRegex(TypeError, "retained storage provider"):
                _initialize(app_home, storage_provider=None, binding=_binding())

    def test_start_failure_logs_safe_location_without_retrying_or_exposing_content(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            with (
                patch.object(
                    type(provider),
                    "phase_session",
                    side_effect=RuntimeError("private provider data must not be logged"),
                ) as acquire,
                self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
            ):
                result = _initialize(app_home, storage_provider=provider, binding=_binding())
            self.assertEqual(result.state, "unavailable")
            self.assertIsNone(result.custody)
            acquire.assert_called_once()
            self.assertIn("stage=initialization", captured.output[0])
            self.assertIn("preparation.session.initialization:", captured.output[0])
            self.assertNotIn("private provider data", captured.output[0])

    def test_current_policy_rejects_an_excessive_sealed_request_without_creating_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            binding = _binding()
            with closing(connect_existing_database(database_path(app_home))) as connection:
                SQLiteComputerDelegationPolicyStore(connection).replace_policy(
                    expected_revision=None,
                    policy=ComputerDelegationPolicy(maximum_computer_allowance=1),
                )
            result = _initialize(app_home, storage_provider=provider, binding=binding)
            self.assertEqual(result.state, "unavailable")
            self.assertIsNone(result.custody)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                counts = connection.execute(
                    "SELECT (SELECT COUNT(*) FROM jobs), (SELECT COUNT(*) FROM runs), "
                    "(SELECT COUNT(*) FROM agent_run_sequential_delegations)"
                ).fetchone()
                self.assertEqual(tuple(counts), (0, 0, 0))

    def test_initialization_atomically_starts_job_and_run_with_zero_moves(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            with closing(connect_existing_database(database_path(app_home))) as connection:
                prior_events = SQLiteEventStore(connection).list_events()
            binding = _binding()
            result = _initialize(app_home, storage_provider=provider, binding=binding)

            self.assertEqual(result.state, "initialized")
            assert result.custody is not None
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(result.custody)
            with self.assertRaisesRegex(TypeError, "nonserializable"):
                pickle.dumps(result.custody)

            claim = result.custody.claim_for_worker_launch()
            self.assertIsInstance(claim, InitializedSequentialAgentSessionClaim)
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(claim)
            with self.assertRaisesRegex(TypeError, "nonserializable"):
                pickle.dumps(claim)
            self.assertIsInstance(claim.job, Job)
            self.assertIsInstance(claim.run, Run)
            self.assertIs(claim.job.state, JobState.RUNNING)
            self.assertIs(claim.run.state, RunState.RUNNING)
            self.assertEqual(claim.run.job_id, claim.job.id)
            self.assertIs(claim.delegation.state, SequentialRunDelegationState.ACTIVE)
            self.assertEqual(claim.delegation.revision, 1)
            self.assertEqual(claim.delegation.scope.job_id, claim.job.id)
            self.assertEqual(claim.delegation.scope.run_id, claim.run.id)
            self.assertEqual(claim.job.payload["binding"], binding.payload)
            self.assertIs(claim.binding, binding)
            self.assertEqual(claim.authority_scope.payload["binding_digest"], binding.digest)
            with self.assertRaisesRegex(RuntimeError, "already claimed"):
                result.custody.claim_for_worker_launch()

            with closing(connect_existing_database(database_path(app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                prefix = SQLiteSequentialRunDelegationStore(connection).get_move_prefix(
                    claim.run.id
                )
                self.assertEqual(runtime.list_moves_for_run(claim.run.id), ())
                self.assertIsNotNone(prefix)
                assert prefix is not None
                self.assertEqual(prefix.delegation_id, claim.delegation.delegation_id)
                self.assertEqual(prefix.run_id, claim.run.id)
                self.assertEqual(prefix.move_count, 0)
                self.assertIsNone(prefix.last_move_id)
                self.assertIsNone(prefix.last_move_state)
                events = SQLiteEventStore(connection).list_events()[len(prior_events) :]
                durable_row = connection.execute(
                    """
                    SELECT delegation_scope_json, state, revision
                    FROM agent_run_sequential_delegations
                    WHERE delegation_id = ?
                    """,
                    (claim.delegation.delegation_id,),
                ).fetchone()

        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                "kernel.job.created",
                "kernel.job.state_changed",
                "kernel.run.created",
                "kernel.run.state_changed",
            ),
        )
        assert durable_row is not None
        self.assertEqual(durable_row["state"], "active")
        self.assertEqual(durable_row["revision"], 1)
        persisted = durable_row["delegation_scope_json"] + repr(claim.job.payload)
        for forbidden in (
            '"request"',
            '"settings"',
            '"plan"',
            '"recipe"',
            '"pid"',
            '"goal"',
            '"output"',
            '"content"',
        ):
            self.assertNotIn(forbidden, persisted.lower())

    def test_session_proof_types_reject_direct_construction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(
                app_home,
                storage_provider=provider,
                binding=_binding(),
            )
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()

            with self.assertRaisesRegex(TypeError, "claim is not mintable"):
                InitializedSequentialAgentSessionClaim(
                    storage_provider=object(),
                    _guard=object(),
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    binding=claim.binding,
                    authority_scope=claim.authority_scope,
                )
            with self.assertRaisesRegex(TypeError, "custody is not mintable"):
                InitializedSequentialAgentSessionCustody(
                    storage_provider=object(),
                    _guard=object(),
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    binding=claim.binding,
                    authority_scope=claim.authority_scope,
                )
            with self.assertRaisesRegex(TypeError, "predicate is not mintable"):
                InitializedSequentialAgentSessionPredicate(
                    _guard=object(),
                    job=claim.job,
                    run=claim.run,
                    delegation=claim.delegation,
                    binding=claim.binding,
                    authority_scope=claim.authority_scope,
                    currentness=object(),
                    storage=object(),
                    expected_history=claim._history,
                )

    def test_invalid_prevalidated_lineage_rolls_back_without_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            with closing(connect_existing_database(database_path(app_home))) as connection:
                events_before = SQLiteEventStore(connection).list_events()
            binding = _binding()
            seed = _scope_seed(binding)
            invalid = replace(
                seed,
                computer_binding_digest=_DIGEST_8,
            )
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            computer_policy, computer_limits = _computer_profile()

            result = _initialize_sequential_agent_session_for_test_fixture(
                app_home=app_home,
                storage_provider=provider,
                initiator=initiator,
                binding=binding,
                authority_scope=sequential_agent_run_authority_scope(
                    initiator=initiator,
                    binding=binding,
                    plan_commitment=_PLAN_COMMITMENT,
                ),
                delegation_scope_seed=invalid,
                computer_policy=computer_policy,
                computer_limits=computer_limits,
            )

            self.assertEqual(result.state, "unavailable")
            self.assertIsNone(result.custody)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())
                self.assertEqual(SQLiteEventStore(connection).list_events(), events_before)
                count = connection.execute(
                    "SELECT COUNT(*) FROM agent_run_sequential_delegations"
                ).fetchone()[0]
            self.assertEqual(count, 0)

    def test_delegation_revision_cas_revokes_then_closes_exactly_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()

            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                revoked = revoke_sequential_run_delegation(
                    claim.delegation,
                    transitioned_at="2026-08-01T12:00:03Z",
                )
                with transactions.transaction() as scope:
                    persisted_revoked = store.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=revoked,
                    )
                self.assertEqual(persisted_revoked, revoked)
                with (
                    transactions.transaction() as scope,
                    self.assertRaises(SequentialRunDelegationCompareAndSetError),
                ):
                    store.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=revoked,
                    )
                closed = close_sequential_run_delegation(
                    revoked,
                    terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
                    transitioned_at="2026-08-01T12:00:04Z",
                )
                with transactions.transaction() as scope:
                    persisted_closed = store.compare_and_set(
                        scope=scope,
                        expected_revision=2,
                        expected_state=SequentialRunDelegationState.REVOKED,
                        replacement=closed,
                    )
                self.assertEqual(store.get(closed.delegation_id), persisted_closed)
                self.assertIs(persisted_closed.state, SequentialRunDelegationState.CLOSED)
                self.assertEqual(persisted_closed.revision, 3)

    def test_custody_and_claim_reject_cross_thread_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
            assert initialized.custody is not None
            custody_errors: list[BaseException] = []

            def wrong_thread_claim() -> None:
                try:
                    initialized.custody.claim_for_worker_launch()
                except BaseException as exc:
                    custody_errors.append(exc)

            thread = threading.Thread(target=wrong_thread_claim)
            thread.start()
            thread.join()
            self.assertEqual(len(custody_errors), 1)
            self.assertRegex(str(custody_errors[0]), "another thread")

            claim = initialized.custody.claim_for_worker_launch()
            claim_errors: list[BaseException] = []

            def wrong_thread_read() -> None:
                try:
                    _ = claim.job
                except BaseException as exc:
                    claim_errors.append(exc)

            thread = threading.Thread(target=wrong_thread_read)
            thread.start()
            thread.join()
            self.assertEqual(len(claim_errors), 1)
            self.assertRegex(str(claim_errors[0]), "another thread")

    def test_move_and_frame_delivery_predicates_fail_after_revocation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()
            storage = RunStorage(provider, claim._history)
            resources.callback(storage.close)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteRuntimeStore(connection)
                currentness = _ExactCurrentness(claim)
                predicate = claim.bind_move_session_predicate(
                    currentness=currentness, storage=storage
                )
                with storage.write("fixture.move") as phase:
                    scope = phase.scope
                    runtime = phase.session.runtime_commands
                    revision = predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                    self.assertEqual(revision, 1)
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=claim.run.id,
                        move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
                        payload={"schema_id": "test.closed.metadata.v1"},
                        actor_id=claim.job.payload["agent_provider_plugin_id"],
                    )
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=claim.job.payload["agent_provider_plugin_id"],
                    )
                with storage.write("fixture.move") as phase:
                    scope = phase.scope
                    runtime = phase.session.runtime_commands
                    move = runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.COMPLETED,
                        actor_id=claim.job.payload["agent_provider_plugin_id"],
                    )
                self.assertTrue(
                    predicate.accept_callback_settlement(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                        move=move,
                    )
                )
                prefix = SQLiteSequentialRunDelegationStore(connection).get_move_prefix(
                    claim.run.id
                )
                self.assertIsNotNone(prefix)
                assert prefix is not None
                self.assertEqual(prefix.move_count, 1)
                self.assertEqual(prefix.last_move_id, move.id)
                self.assertIs(prefix.last_move_state, MoveState.COMPLETED)
                self.assertTrue(
                    predicate.frame_delivery_is_current(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                )
                currentness.current = False
                with (
                    storage.write("fixture.admission") as phase,
                    self.assertRaisesRegex(RuntimeError, "binding or authority"),
                ):
                    predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=2,
                    )
                self.assertEqual(len(store.list_moves_for_run(claim.run.id)), 1)
                currentness.current = True
                delegation_store = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                revoked = revoke_sequential_run_delegation(
                    claim.delegation,
                    transitioned_at="2026-08-01T12:00:03Z",
                )
                with transactions.transaction() as scope:
                    delegation_store.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=revoked,
                    )
                with (
                    storage.write("fixture.admission") as phase,
                    self.assertRaisesRegex(RuntimeError, "not live"),
                ):
                    predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=phase,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=2,
                    )
                self.assertFalse(
                    predicate.frame_delivery_is_current(
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
                )

    def test_computer_admission_returns_the_exact_post_reservation_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            initialized = _initialize(app_home, storage_provider=provider, binding=_binding())
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()
            with closing(RunStorage(provider, claim._history)) as storage:
                predicate = claim.bind_move_session_predicate(
                    currentness=_ExactCurrentness(claim),
                    storage=storage,
                )
                with storage.write("fixture.admission") as phase:
                    revision = predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=phase,
                        role=SequentialMoveRole.COMPUTER_EXECUTION,
                        callback_ordinal=1,
                    )

            self.assertEqual(claim.delegation.revision, 1)
            self.assertEqual(revision, 2)

    def test_profile_limits_and_foreign_contract_identity_reject_before_job_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = _initialized_home(Path(tmpdir))
            provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            binding = _binding()
            for invalid_seed in (
                replace(_scope_seed(binding), predicate_count=17),
                replace(_scope_seed(binding), allowance_total=17),
                replace(_scope_seed(binding), expires_at="2026-08-01T13:00:03Z"),
            ):
                initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
                computer_policy, computer_limits = _computer_profile()
                result = _initialize_sequential_agent_session_for_test_fixture(
                    app_home=app_home,
                    storage_provider=provider,
                    initiator=initiator,
                    binding=binding,
                    authority_scope=sequential_agent_run_authority_scope(
                        initiator=initiator,
                        binding=binding,
                        plan_commitment=_PLAN_COMMITMENT,
                    ),
                    delegation_scope_seed=invalid_seed,
                    computer_policy=computer_policy,
                    computer_limits=computer_limits,
                )
                self.assertEqual(result.state, "unavailable")
            with closing(connect_existing_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())

            foreign = dict(binding.payload)
            foreign["agent_contract_digest"] = _DIGEST_1
            with self.assertRaisesRegex(ValueError, "agent_contract_digest"):
                SequentialAgentRunBinding(foreign)

    def test_bound_memory_group_requires_exact_host_fixed_flow_literals(self) -> None:
        bound = dict(_binding().payload)
        bound.update(
            {
                "memory_mode": "bound",
                "memory_plugin_id": "plugin.memory.example",
                "memory_scope_id": "memory.scope.example",
                "memory_scope_digest": _DIGEST_1,
                "memory_recall_provider_id": "memory.recall.example",
                "memory_recall_binding_digest": _DIGEST_2,
                "memory_recall_authority_scope_digest": _DIGEST_3,
                "memory_observe_provider_id": "memory.observe.example",
                "memory_observe_binding_digest": _DIGEST_4,
                "memory_observe_authority_scope_digest": _DIGEST_5,
                "memory_recipient_id": "agent.memory_recipient.sequential_agent.v1",
                "memory_downstream_flow_id": (
                    "agent.memory_downstream_flow.sequential_bound_model.v1"
                ),
                "memory_policy_id": "agent.memory_policy.persistence_admitted.v1",
                "memory_limits_id": "agent.memory_limits.bounded.v1",
                "memory_recall_dependency_id": "agent.memory_dependency.recall.v1",
                "memory_observe_dependency_id": "agent.memory_dependency.observe.v1",
            }
        )
        self.assertEqual(SequentialAgentRunBinding(bound).payload["memory_mode"], "bound")
        bound["memory_recipient_id"] = "agent.memory_recipient.foreign.v1"
        with self.assertRaisesRegex(ValueError, "memory_recipient_id"):
            SequentialAgentRunBinding(bound)


def _initialized_home(tmpdir: Path) -> Path:
    app_home = ensure_home(tmpdir / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def _initialize(
    app_home: Path,
    *,
    binding: SequentialAgentRunBinding,
    storage_provider,
):
    initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
    computer_policy, computer_limits = _computer_profile()
    return _initialize_sequential_agent_session_for_test_fixture(
        app_home=app_home,
        storage_provider=storage_provider,
        initiator=initiator,
        binding=binding,
        authority_scope=sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=binding,
            plan_commitment=_PLAN_COMMITMENT,
        ),
        delegation_scope_seed=_scope_seed(binding),
        computer_policy=computer_policy,
        computer_limits=computer_limits,
    )


def _scope_seed(binding: SequentialAgentRunBinding) -> SequentialRunDelegationScopeSeed:
    computer = binding.computer_binding
    return SequentialRunDelegationScopeSeed(
        challenge_id="00000000-0000-4000-8000-000000000001",
        invocation_id="00000000-0000-4000-8000-000000000002",
        command_origin="local.cli",
        authority_scope="app_home:/tmp/brane",
        agent_binding_digest=binding.digest,
        computer_binding_digest=binding.computer_binding_digest,
        physical_resource_lock_id=computer["physical_resource_lock_id"],
        principal_digest=computer["principal_digest"],
        policy_digest=computer["policy_digest"],
        limits_digest=computer["limits_digest"],
        predicate_count=1,
        plan_commitment=_PLAN_COMMITMENT,
        allowance_total=2,
        issued_at="2026-08-01T12:00:00Z",
        approved_at="2026-08-01T12:00:01Z",
        consumed_at="2026-08-01T12:00:02Z",
        expires_at="2026-08-01T12:10:02Z",
    )


def _binding() -> SequentialAgentRunBinding:
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id="agent.example",
        provider_plugin_id="plugin.agent.example",
    )
    computer_policy, computer_limits = _computer_profile()
    return SequentialAgentRunBinding(
        {
            "schema_id": "agent.run.sequential.binding.v1",
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "capability_name": "agent.run",
            "host_generation_id": "00000000-0000-4000-8000-000000000003",
            "agent_provider_id": "agent.example",
            "agent_provider_plugin_id": "plugin.agent.example",
            "agent_manifest_digest": _DIGEST_1,
            "agent_runtime_artifact_revision": _DIGEST_2,
            "agent_contract_steward_plugin_id": "ai.branespace.core.agent_runtime",
            "agent_contract_id": "agent.run.sequential.trusted_host.v1",
            "agent_contract_digest": AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
            "agent_runtime_sidecar_steward_plugin_id": "ai.branespace.core.agent_runtime",
            "agent_runtime_sidecar_contract_id": "agent.run.sequential.trusted_host.v1",
            "agent_runtime_sidecar_contract_digest": AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
            "agent_worker_handler_facet_id": "agent.run.worker_handler.sequential.v1",
            "agent_settings_revision": None,
            "model_provider_id": "model.example",
            "model_provider_plugin_id": "plugin.model.example",
            "model_id": "example-model",
            "model_manifest_digest": _DIGEST_4,
            "model_runtime_artifact_revision": _DIGEST_5,
            "model_contract_steward_plugin_id": "ai.branespace.core.models",
            "model_contract_id": "model.infer.v1",
            "model_contract_digest": MODEL_INFER_CONTRACT_DIGEST,
            "model_runtime_sidecar_steward_plugin_id": "ai.branespace.core.models",
            "model_runtime_sidecar_contract_id": "model.infer.v1",
            "model_runtime_sidecar_contract_digest": MODEL_INFER_CONTRACT_DIGEST,
            "model_authority_scope_schema_id": "model.infer.authority_scope.v1",
            "model_authority_scope_digest": _DIGEST_7,
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_scope_id": None,
            "memory_scope_digest": None,
            "memory_recall_provider_id": None,
            "memory_recall_binding_digest": None,
            "memory_recall_authority_scope_digest": None,
            "memory_observe_provider_id": None,
            "memory_observe_binding_digest": None,
            "memory_observe_authority_scope_digest": None,
            "memory_recipient_id": None,
            "memory_downstream_flow_id": None,
            "memory_policy_id": None,
            "memory_limits_id": None,
            "memory_recall_dependency_id": None,
            "memory_observe_dependency_id": None,
            "computer_binding": {
                "schema_id": "computer.execute.binding.trusted_host.run_delegated.v1",
                "schema_version": 1,
                "profile_id": "computer.execute.run_delegated.agent_sequential.v1",
                "capability_name": "computer.execute",
                "host_generation_id": "00000000-0000-4000-8000-000000000003",
                "provider_id": "computer.example",
                "provider_plugin_id": "plugin.computer.example",
                "activated_manifest_digest": _DIGEST_1,
                "runtime_artifact_revision": _DIGEST_2,
                "contract_steward_plugin_id": "ai.branespace.core.computer_resources",
                "contract_id": "computer.execute.trusted_host.posix_argv.v1",
                "contract_digest": COMPUTER_POSIX_CONTRACT_DIGEST,
                "runtime_sidecar_steward_plugin_id": "ai.branespace.core.computer_resources",
                "runtime_sidecar_contract_id": "computer.execute.trusted_host.posix_argv.v1",
                "runtime_sidecar_contract_digest": COMPUTER_POSIX_CONTRACT_DIGEST,
                "resource_reference": "00000000-0000-4000-8000-000000000004",
                "provider_resource_id": "local-machine",
                "resource_descriptor_revision": "descriptor-v1",
                "resource_descriptor_digest": _DIGEST_4,
                "physical_resource_lock_id": _DIGEST_5,
                "platform_family": "posix",
                "principal_class": "current_user",
                "principal_digest": _DIGEST_6,
                "trust_class": "trusted_host",
                "containment": "none",
                "policy_digest": computer_policy.digest,
                "limits_digest": computer_limits.digest,
            },
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "runtime_requirement_digest": requirement.digest,
        }
    )


def _computer_profile() -> tuple[SequentialRunComputerPolicy, SequentialRunComputerLimits]:
    limits = sequential_run_computer_limits_from_direct(
        ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=30_000,
            stdout_bytes=65_536,
            stderr_bytes=65_536,
            argument_count=64,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=None,
            command_line_unit="none",
            concurrency=1,
        ),
        platform_family="posix",
    )
    policy = seal_sequential_run_computer_policy(
        presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        limits=limits,
        predicate_count=1,
        computer_allowance=2,
        delegation_lifetime_seconds=600,
    )
    return policy, limits


class _ExactCurrentness:
    def __init__(self, claim: InitializedSequentialAgentSessionClaim) -> None:
        self._claim = claim
        self.current = True

    def session_is_current_in_current_transaction(self, **values: object) -> bool:
        phase = values["storage_phase"]
        phase.owner.require_phase(phase, scope=values["scope"])
        assert phase.owner.provider is self._claim._storage_provider
        assert values["job"] == self._claim.job
        assert values["run"] == self._claim.run
        assert values["binding"] is self._claim.binding
        assert values["authority_scope"] is self._claim.authority_scope
        return self.current


if __name__ == "__main__":
    unittest.main()
