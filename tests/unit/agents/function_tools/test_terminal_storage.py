"""Actual terminal writer, receipt validation and detached failure classification."""

import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    closed_writer_lifetime_active,
    repository_write,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.execution.test_terminalization import (
    _arrange_clean_worker,
)
from tests.support.agents.sequential.terminalization import _Lifecycle, _NoopTerminalFence


class TerminalStorageTests(unittest.TestCase):
    def test_cas_loss_classification_reads_without_reentering_the_terminal_writer(self):
        writes, reads = [], []
        write, read = RunStorage.write, RunStorage.read

        def observed_write(owner, operation):
            writes.append(operation)
            return write(owner, operation)

        def observed_read(owner, operation):
            reads.append(operation)
            return read(owner, operation)

        with (
            patch.object(RunStorage, "write", observed_write),
            patch.object(RunStorage, "read", observed_read),
            patch.object(
                SQLiteConversationSession,
                "apply_sequential_terminal",
                side_effect=SequentialRunDelegationCompareAndSetError("lost CAS"),
            ),
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(
            (result.state, result.reason_code), ("unavailable", "delegation_revision_changed")
        )
        self.assertEqual(writes, ["run_terminal_commit"])
        self.assertEqual(reads, ["run_terminal_cas_readback"])
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)

    def test_fixed_terminal_reuses_prepared_roots_before_native_updates(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native
        from branespace.data_layer.common.agent_custody.terminal import facts as preparation

        original, acquired, reads = native.apply_sequential_terminal, [], []
        prepare = preparation.prepare_sequential_terminal

        def capture(*args, **kwargs):
            facts = prepare(*args, **kwargs)
            acquired.append(facts)
            return facts

        def apply(session, command, *, scope):
            with (
                patch.object(session.runtime, "get_job", wraps=session.runtime.get_job) as job,
                patch.object(session.runtime, "get_run", wraps=session.runtime.get_run) as run,
            ):
                result = original(session, command, scope=scope)
            # The writer uses the two prepared parents through their state transitions.
            reads.append((job.call_count, run.call_count))
            return result

        with (
            patch.object(preparation, "prepare_sequential_terminal", capture),
            patch.object(native, "apply_sequential_terminal", apply),
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(len(acquired), 1)
        self.assertEqual(reads, [(0, 0)])
        self.assertIs(acquired[0].job.state, JobState.RUNNING)
        self.assertIs(self.job_state(), JobState.COMPLETED)
        self.assert_released()

    def test_fixed_terminal_rejects_modified_prepared_root(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native
        from branespace.data_layer.common.agent_custody.terminal import facts as preparation

        original, reached = preparation.prepare_sequential_terminal, []

        def changed(*args, **kwargs):
            facts = original(*args, **kwargs)
            reached.append(True)
            object.__setattr__(facts.job, "updated_at", "changed-after-acquisition")
            return facts

        with (
            patch.object(preparation, "prepare_sequential_terminal", changed),
            patch.object(native._TerminalWrites, "apply") as write,
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(reached, [True])
        write.assert_not_called()
        self.assertIs(self.job_state(), JobState.RUNNING)
        self.assert_released()

    def test_caught_terminal_command_replay_aborts_the_original_writer(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native

        original, rejected = native.apply_sequential_terminal, []

        def replayed(session, command, *, scope):
            result = original(session, command, scope=scope)
            with self.assertRaises(TransactionScopeError):
                original(session, command, scope=scope)
            rejected.append(True)
            return result

        with patch.object(native, "apply_sequential_terminal", replayed):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(rejected, [True])
        self.assertIs(self.job_state(), JobState.RUNNING)
        self.assert_released()

    def test_fixed_terminal_rejects_custom_backing_without_invoking_it(self):
        from types import MappingProxyType

        from branespace.data_layer.common.agent_custody.terminal import command as native
        from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

        original, callbacks = native.apply_sequential_terminal, []

        class CustomMapping(dict):
            def items(self):
                callbacks.append("mapping")
                return super().items()

        class CustomSequence:
            def __iter__(self):
                callbacks.append("array")
                return iter(())

        for kind in ("mapping", "array"):
            reached = []

            def substitute(session, command, *, scope, _kind=kind, _reached=reached):
                _reached.append(True)
                if _kind == "mapping":
                    value = MappingProxyType(CustomMapping(command.replacement.scope.payload))
                    object.__setattr__(command.replacement.scope, "payload", value)
                else:
                    value = FrozenJsonArray(iter(()))
                    value._values = CustomSequence()
                    command.event_payload["untrusted"] = value
                return original(session, command, scope=scope)

            with (
                self.subTest(kind=kind),
                patch.object(
                    native,
                    "apply_sequential_terminal",
                    substitute,
                ),
            ):
                result = self.terminalizer.terminalize_success(**self.values)
            self.assertEqual(result.state, "unavailable")
            self.assertEqual(reached, [True])
            self.assertEqual(callbacks, [])
            self.assertIs(self.job_state(), JobState.RUNNING)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        arranged = self.arranged = _arrange_clean_worker(
            root, resources=self.enterContext(ExitStack())
        )
        selected = self.enterContext(select_core_storage(arranged.app_home))
        self.provider = selected.conversation_storage()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = RunStorage(self.provider, history)
        self.addCleanup(self.storage.close)
        self.phases = []
        self.terminalizer = SequentialAgentRunTerminalizer(
            storage=self.storage, fence_for_phase=self.fence_for_phase
        )
        self.values = dict(
            job_id=arranged.claim.job.id,
            run_id=arranged.claim.run.id,
            delegation_id=arranged.claim.delegation.delegation_id,
            expected_delegation_revision=1,
            lifecycle_owner=_Lifecycle(cancellation_revoked=False),
            worker=arranged.worker,
            provider_result=arranged.provider_result,
            recorded_at="2026-08-01T12:00:03Z",
        )

    def test_fixed_terminal_rejects_another_delegation_before_any_fragment(self):
        from uuid import uuid4

        from branespace.data_layer.common.agent_custody.terminal import command as native

        original, reached = native.apply_sequential_terminal, []

        def substitute(session, command, *, scope):
            reached.append(True)
            command.replacement.scope.payload["delegation_id"] = str(uuid4())
            return original(session, command, scope=scope)

        with (
            patch.object(
                native,
                "apply_sequential_terminal",
                substitute,
            ),
            patch.object(native._TerminalWrites, "apply") as write,
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(reached, [True])
        write.assert_not_called()
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)

    def fence_for_phase(self, phase):
        self.storage.require_phase(phase, scope=phase.scope)
        for old in self.phases:
            with self.assertRaises(TransactionScopeError):
                old.require()
        self.phases.append(phase)
        return _NoopTerminalFence()

    def job_state(self):
        with self.storage.read("test_terminal_state") as phase:
            return phase.session.runtime.get_job(self.values["job_id"]).state

    def assert_released(self):
        self.assertIsNone(self.storage._phase)
        self.assertEqual(self.provider.connection_owner.state().active, 0)
        for phase in self.phases:
            with self.assertRaises(TransactionScopeError):
                phase.require()

    def test_commit_and_receipt_validation_use_one_retired_writer(self):
        result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.COMPLETED)

    def test_failed_terminal_write_proves_rollback_after_lease_retirement(self):
        def fail(phase):
            self.fence_for_phase(phase)
            phase.session.events.append(
                event_type="fixture.terminal.rollback",
                actor_id="local.node.operator",
                source="fixture",
                payload={"schema_version": 1},
            )
            raise RuntimeError("bounded terminal failure")

        self.terminalizer._fence_for_phase = fail
        result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "unavailable")
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)
        with self.storage.read("test_rolled_back_event") as phase:
            self.assertEqual(
                phase.session.events.list_events_by_type(
                    event_types=("fixture.terminal.rollback",)
                ),
                (),
            )

    def test_lost_commit_ack_preserves_durable_result_as_unknown_without_readback(self):
        original = RunStorage.write

        @contextmanager
        def lost_ack(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == "run_terminal_commit":
                raise TransactionCommitOutcomeUnknownError("lost terminal acknowledgement")

        with patch.object(RunStorage, "write", lost_ack):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "outcome_unknown")
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.COMPLETED)

    def test_failed_cleanup_withholds_committed_terminal_without_readback_or_replay(self):
        original = RunStorage.write

        @contextmanager
        def failed_cleanup(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == "run_terminal_commit":
                raise TransactionCommittedCleanupError("terminal cleanup unconfirmed")

        with patch.object(RunStorage, "write", failed_cleanup):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "outcome_unknown")
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.COMPLETED)

    def test_failure_before_phase_yield_requires_actual_rollback_proof(self):
        def fail(phase):
            self.fence_for_phase(phase)
            raise RuntimeError("terminal fence unavailable")

        self.terminalizer._fence_for_phase = fail
        with patch.object(
            SQLiteUnitOfWork,
            "require_rolled_back",
            side_effect=TransactionOutcomeUnknownError("rollback witness unavailable"),
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "outcome_unknown")
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)

    def test_missing_terminal_receipt_rolls_back_without_reporting_success(self):
        with patch.object(
            _NoopTerminalFence,
            "require_terminal_readback",
            side_effect=RuntimeError("terminal receipt unavailable"),
        ) as readback:
            result = self.terminalizer.terminalize_success(**self.values)
        readback.assert_called_once()
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)
        with self.storage.read("test_terminal_rollback") as phase:
            self.assertEqual(
                phase.session.sequential_delegations.get(self.values["delegation_id"]),
                self.arranged.claim.delegation,
            )
            self.assertEqual(
                phase.session.runtime.get_run(self.values["run_id"]), self.arranged.claim.run
            )
            self.assertIsNone(
                phase.session.events.get_event(readback.call_args.kwargs["terminal_event"].id)
            )


class _CommandManager:
    """Native mutation/owner witness without a database or acknowledgement stub."""

    def __init__(self, connection):
        self._connection, self._uncertain, self._storage_phase = connection, False, None
        self._scope = SimpleNamespace(
            manager=self,
            connection=connection,
            thread_id=get_ident(),
            outcome="active",
        )
        self.mutations, self.observations, self.steps = 0, [], []
        self.fail_at = None
        self.fail_final_observation = False

    def require_active(self, scope):
        if scope is not self._scope or scope.outcome != "active":
            raise TransactionScopeError("Native command owner changed.")

    def accept_phase_owned_writes(self, scope):
        self._storage_phase.accept_owned_writes(scope)

    def observe(self):
        self.require_active(self._scope)
        self.observations.append(self.mutations)
        if self.fail_final_observation and self.mutations:
            raise TransactionScopeError("Native command witness unavailable.")
        return self.mutations

    def write(self, step):
        self.mutations += 1
        self.steps.append((step, closed_writer_lifetime_active(self, self._scope)))
        if step == self.fail_at:
            raise RuntimeError("Native command fragment failed.")


class _CommandRuntime:
    def __init__(self, connection, transactions, job, run):
        self._connection, self._transactions = connection, transactions
        self.job, self.run = job, run

    def update_job_state(self, *, job_id, state):
        if job_id != self.job.id:
            raise AssertionError("Wrong Job selector.")
        self._transactions.write("job")
        self.job = replace(self.job, state=state)
        return self.job

    def update_run_state(self, *, run_id, state):
        if run_id != self.run.id:
            raise AssertionError("Wrong Run selector.")
        self._transactions.write("run")
        self.run = replace(self.run, state=state)
        return self.run


class _CommandEvents:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def append(self, **fields):
        self._transactions.write("event")
        return Event(self._transactions.mutations, str(uuid4()), **fields, created_at="fixture")


class _CommandDelegations:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def compare_and_set(self, *, scope, expected_revision, expected_state, replacement):
        self._transactions.require_active(scope)
        if (expected_revision, expected_state) != (1, "active"):
            raise AssertionError("Wrong delegation CAS selector.")
        with repository_write(self, scope):
            self._transactions.write("delegation")
        return replacement


class NativeTerminalCommandOwnershipTests(unittest.TestCase):
    def fixture(self):
        from branespace.data_layer.common.agent_custody.terminal.command import (
            TerminalCommandAdapter,
        )

        connection = object()
        manager = _CommandManager(connection)
        job = Job("job", "fixture", JobState.RUNNING, {}, "fixture", "fixture")
        run = Run("run", job.id, RunState.RUNNING, "fixture", "fixture")
        session = SimpleNamespace(
            _connection=connection,
            transactions=manager,
            runtime=_CommandRuntime(connection, manager, job, run),
            events=_CommandEvents(connection, manager),
            sequential_delegations=_CommandDelegations(connection, manager),
        )
        phase = manager._storage_phase = StorageObservationPhase(
            session=session,
            scope=manager._scope,
            observation=None,
            observe=manager.observe,
            active=lambda: True,
        )
        self.addCleanup(phase.close)
        command = SimpleNamespace(
            job=job,
            run=run,
            delegation=SimpleNamespace(revision=1, state="active"),
            replacement=object(),
            run_state=RunState.COMPLETED,
            job_state=JobState.COMPLETED,
            event_type="kernel.capability.invocation.traced",
            event_actor_id="fixture",
            event_source="kernel.capabilities.invocation",
            event_payload={},
            run_actor_id="fixture",
            job_actor_id="fixture",
        )
        adapter = TerminalCommandAdapter(
            _CommandRuntime,
            _CommandEvents,
            _CommandDelegations,
            _CommandManager,
        )
        manager.observations.clear()
        return session, phase, command, adapter

    def test_fixed_command_reconciles_all_writes_before_releasing_owner_to_validator(self):
        from branespace.data_layer.common.agent_custody.terminal.command import _apply_fixed_writes

        session, phase, command, adapter = self.fixture()
        result = _apply_fixed_writes(session, phase, command, adapter)
        manager = session.transactions
        self.assertIs(result.command, command)
        self.assertIs(result.job.state, JobState.COMPLETED)
        self.assertIs(result.run.state, RunState.COMPLETED)
        self.assertEqual(
            [step for step, _ in manager.steps],
            ["event", "delegation", "run", "event", "job", "event"],
        )
        self.assertTrue(all(owned for _, owned in manager.steps))
        self.assertEqual(manager.observations, [0, 6])
        self.assertIsNone(manager._closed_writer_lifetime)
        self.assertFalse(hasattr(phase.scope, "_closed_writer_exit"))
        # A validator's DML, even when its data is restored by savepoint rollback,
        # remains visible after command ownership has been relinquished.
        manager.mutations += 2
        with self.assertRaises(TransactionScopeError):
            phase.finish()

    def test_failed_intermediate_native_write_never_acknowledges_or_keeps_command_owner(self):
        from branespace.data_layer.common.agent_custody.terminal.command import _apply_fixed_writes

        session, phase, command, adapter = self.fixture()
        session.transactions.fail_at = "run"
        with self.assertRaises(RuntimeError):
            _apply_fixed_writes(session, phase, command, adapter)
        self.assertIsNone(session.transactions._closed_writer_lifetime)
        self.assertFalse(hasattr(phase.scope, "_closed_writer_exit"))
        self.assertEqual(session.transactions.observations, [0])
        with self.assertRaises(TransactionScopeError):
            phase.finish()

    def test_other_event_commands_retain_their_ordinary_fragment_guards(self):
        from branespace.data_layer.common.agent_custody.terminal.command import _apply_fixed_writes

        session, phase, command, adapter = self.fixture()
        command.event_type = "fixture.unrelated"
        _apply_fixed_writes(session, phase, command, adapter)
        self.assertTrue(session.transactions.steps)
        self.assertFalse(any(owned for _, owned in session.transactions.steps))
        phase.finish()

    def test_missing_final_native_witness_never_acknowledges_the_combined_writes(self):
        from branespace.data_layer.common.agent_custody.terminal.command import _apply_fixed_writes

        session, phase, command, adapter = self.fixture()
        accepted = phase._accepted
        session.transactions.fail_final_observation = True
        with self.assertRaises(TransactionScopeError):
            _apply_fixed_writes(session, phase, command, adapter)
        self.assertIs(phase._accepted, accepted)
        self.assertIsNone(session.transactions._closed_writer_lifetime)
        self.assertFalse(hasattr(phase.scope, "_closed_writer_exit"))

    def test_substituted_writer_keeps_fresh_guards_and_rejects_an_intermediate_rollback(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native

        session, phase, command, adapter = self.fixture()
        original = native._TerminalWrites.apply
        entered = []

        def substituted(writer, value):
            manager = writer.session.transactions
            entered.append(closed_writer_lifetime_active(manager, phase.scope))
            manager.mutations += 2  # DML then rollback: final data equality is insufficient.
            return original(writer, value)

        with (
            patch.object(native._TerminalWrites, "apply", substituted),
            self.assertRaises(TransactionScopeError),
        ):
            native._apply_fixed_writes(session, phase, command, adapter)
        self.assertEqual(entered, [False])
        self.assertEqual(session.transactions.steps, [])

    def test_rebound_writer_class_keeps_fresh_guards_before_its_first_fragment(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native

        session, phase, command, adapter = self.fixture()
        entered = []
        accepted = phase._accepted

        class SubstitutedWrites(native._TerminalWrites):
            def apply(self, value):
                manager = self.session.transactions
                entered.append(closed_writer_lifetime_active(manager, self.phase.scope))
                manager.mutations += 2  # DML and rollback before the original first guard.
                return super().apply(value)

        with (
            patch.object(native, "_TerminalWrites", SubstitutedWrites),
            self.assertRaises(TransactionScopeError),
        ):
            native._apply_fixed_writes(session, phase, command, adapter)
        self.assertEqual(entered, [False])
        self.assertEqual(session.transactions.steps, [])
        self.assertEqual(session.transactions.observations, [2])
        self.assertIs(phase._accepted, accepted)
        self.assertIsNone(getattr(session.transactions, "_closed_writer_lifetime", None))
        self.assertFalse(hasattr(phase.scope, "_closed_writer_exit"))

    def test_rebound_command_helpers_are_ineligible_even_with_original_methods(self):
        from branespace.data_layer.common.agent_custody.terminal import command as native

        session, _, _, adapter = self.fixture()
        for name in ("_TerminalWrites", "RuntimeService"):
            with self.subTest(helper=name):
                replacement = type("SubstitutedHelper", (getattr(native, name),), {})
                with patch.object(native, name, replacement):
                    self.assertFalse(adapter.matches(session))
                self.assertTrue(adapter.matches(session))

    def test_native_adapters_pin_every_original_participant_and_substitution_falls_back(self):
        for dialect in ("mysql", "oracle", "postgresql", "sqlserver"):
            with self.subTest(dialect=dialect):
                module = import_module(
                    f"branespace.data_layer.{dialect}.agents.composition.session"
                )
                adapter, connection = module._TERMINAL_COMMAND, object()
                participants = [object.__new__(cls) for cls, _ in adapter.participants]
                manager = participants[-1]
                for owner in participants:
                    owner._connection = connection
                for owner in participants[:-1]:
                    owner._transactions = manager
                session = SimpleNamespace(
                    _connection=connection,
                    runtime=participants[0],
                    events=participants[1],
                    sequential_delegations=participants[2],
                    transactions=manager,
                )
                self.assertTrue(adapter.matches(session))
                for owner, method in zip(
                    participants,
                    (
                        "update_run_state",
                        "append",
                        "compare_and_set",
                        "require_active",
                    ),
                    strict=True,
                ):
                    with patch.object(owner, method, wraps=getattr(owner, method)):
                        self.assertFalse(adapter.matches(session))
                helper_module = import_module(type(participants[0]).__module__)
                with patch.object(helper_module, "_run", wraps=helper_module._run):
                    self.assertFalse(adapter.matches(session))
                if dialect != "postgresql":
                    mutation = import_module(f"branespace.data_layer.{dialect}.database.mutations")
                    with patch.object(mutation, "execute", wraps=mutation.execute):
                        self.assertFalse(adapter.matches(session))
                self.assertTrue(adapter.matches(session))
                with patch.object(participants[0], "_transactions", object()):
                    self.assertFalse(adapter.matches(session))
                if dialect == "postgresql":
                    moved = import_module(
                        "branespace.data_layer.postgresql.agents.composition.adapters"
                    )
                    for name in ("_INVOCATION_GRAPH", "_CONTEXT_GRAPH", "_PERSONAL_READS"):
                        self.assertIs(getattr(module, name), getattr(moved, name))
