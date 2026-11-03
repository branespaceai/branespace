"""Actual terminal commit/readback leases and detached failure classification."""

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
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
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
    @contextmanager
    def fixed_terminal_candidate(self):
        with (
            patch.object(RunStorage, "terminal_commit_writer", RunStorage._admitted_terminal_commit_writer),
            patch.object(SequentialAgentRunTerminalizer, "_persist_terminal",
                         SequentialAgentRunTerminalizer._persist_terminal_fixed),
        ):
            yield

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

            with self.subTest(kind=kind), self.fixed_terminal_candidate(), patch.object(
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

        with self.fixed_terminal_candidate(), patch.object(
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

    def test_commit_and_readback_use_distinct_retired_phases(self):
        result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(len(self.phases), 2)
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

    def test_missing_readback_never_reports_success_after_committed_terminal_write(self):
        def fail_readback(phase):
            fence = self.fence_for_phase(phase)
            if phase.operation == "run_terminal_readback":
                raise RuntimeError("terminal readback unavailable")
            return fence

        self.terminalizer._fence_for_phase = fail_readback
        result = self.terminalizer.terminalize_success(**self.values)
        self.assertEqual(result.state, "outcome_unknown")
        self.assert_released()
        self.assertIs(self.job_state(), JobState.COMPLETED)
