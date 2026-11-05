"""Actual terminal writer, receipt validation and detached failure classification."""

import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialAgentRunTerminalizer,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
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
            patch.object(SQLiteConversationSession, "apply_sequential_terminal",
                         side_effect=SequentialRunDelegationCompareAndSetError("lost CAS")),
        ):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual((result.state, result.reason_code), ("unavailable", "delegation_revision_changed"))
        self.assertEqual(writes, ["run_terminal_commit"])
        self.assertEqual(reads, ["run_terminal_cas_readback"])
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)

    def test_fixed_terminal_reuses_prepared_roots_before_native_updates(self):
        from branespace.data_layer.agent_custody.terminal import command as native
        from branespace.data_layer.agent_custody.terminal import facts as preparation

        original, acquired, reads = native.apply_sequential_terminal, [], []
        prepare = preparation.prepare_sequential_terminal

        def capture(*args, **kwargs):
            facts = prepare(*args, **kwargs)
            acquired.append(facts)
            return facts

        def apply(session, command, *, scope):
            with (patch.object(session.runtime, "get_job", wraps=session.runtime.get_job) as job,
                  patch.object(session.runtime, "get_run", wraps=session.runtime.get_run) as run):
                result = original(session, command, scope=scope)
            # SQLite currently rereads each UPDATE result once. Neither command
            # equality nor RuntimeService may repeat the original parent reads.
            reads.append((job.call_count, run.call_count))
            return result

        with (patch.object(preparation, "prepare_sequential_terminal", capture),
              patch.object(native, "apply_sequential_terminal", apply)):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(len(acquired), 1)
        self.assertEqual(reads, [(1, 1)])
        self.assertIs(acquired[0].job.state, JobState.RUNNING)
        self.assertIs(self.job_state(), JobState.COMPLETED)
        self.assert_released()

    def test_fixed_terminal_rejects_modified_prepared_root(self):
        from branespace.data_layer.agent_custody.terminal import command as native
        from branespace.data_layer.agent_custody.terminal import facts as preparation

        original, reached = preparation.prepare_sequential_terminal, []

        def changed(*args, **kwargs):
            facts = original(*args, **kwargs)
            reached.append(True)
            object.__setattr__(facts.job, "updated_at", "changed-after-acquisition")
            return facts

        with (patch.object(preparation, "prepare_sequential_terminal", changed),
              patch.object(native._TerminalWrites, "apply") as write):
            result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(reached, [True])
        write.assert_not_called()
        self.assertIs(self.job_state(), JobState.RUNNING)
        self.assert_released()

    def test_caught_terminal_command_replay_aborts_the_original_writer(self):
        from branespace.data_layer.agent_custody.terminal import command as native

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

        from branespace.data_layer.agent_custody.terminal import command as native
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

            with self.subTest(kind=kind), patch.object(
                native, "apply_sequential_terminal", substitute,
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

        from branespace.data_layer.agent_custody.terminal import command as native

        original, reached = native.apply_sequential_terminal, []

        def substitute(session, command, *, scope):
            reached.append(True)
            command.replacement.scope.payload["delegation_id"] = str(uuid4())
            return original(session, command, scope=scope)

        with patch.object(
            native, "apply_sequential_terminal", substitute,
        ), patch.object(native._TerminalWrites, "apply") as write:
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
        with patch.object(_NoopTerminalFence, "require_terminal_readback",
                          side_effect=RuntimeError("terminal receipt unavailable")) as readback:
            result = self.terminalizer.terminalize_success(**self.values)
        readback.assert_called_once()
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(len(self.phases), 1)
        self.assert_released()
        self.assertIs(self.job_state(), JobState.RUNNING)
        with self.storage.read("test_terminal_rollback") as phase:
            self.assertEqual(phase.session.sequential_delegations.get(self.values["delegation_id"]),
                             self.arranged.claim.delegation)
            self.assertEqual(phase.session.runtime.get_run(self.values["run_id"]), self.arranged.claim.run)
            self.assertIsNone(phase.session.events.get_event(readback.call_args.kwargs["terminal_event"].id))
