"""Actual terminal writer, receipt validation and detached failure classification."""

import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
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
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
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
