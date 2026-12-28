"""Acknowledged serial composition across separately owned callback services."""

import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from sqlite3 import ProgrammingError

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _completed_effect,
    _lifecycle_harness,
    _move_metadata,
    _RoleFacts,
    _temporary_harness,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


def sharing_owner(original, read_prefix):
    return SequentialAgentMoveLifecycleOwner(
        job=original._job,
        run=original._run,
        actor_id=original._actor_id,
        storage=original._storage,
        session=original._session,
        read_acknowledged_prefix=read_prefix,
    )


def invoke(owner, facts, effect=None):
    return owner.invoke_model_move(
        move_metadata=_move_metadata(SequentialMoveRole.MODEL_INFERENCE),
        facts=facts,
        execute_effect=effect or (lambda **_: _completed_effect("synthetic result")),
    )


class SharedMovePrefixTests(unittest.TestCase):
    def test_two_owners_extend_the_same_acknowledged_serial_history(self):
        with _temporary_harness() as harness:
            first = harness.owner
            second = sharing_owner(first, lambda **_: tuple(first._records))
            invoke(first, harness.facts)
            result = invoke(second, harness.facts)
            self.assertEqual(result.move.sequence, 2)
            first._read_acknowledged_prefix = lambda **_: tuple(second._records)
            result = invoke(first, harness.facts)
            self.assertEqual(result.move.sequence, 3)
            snapshot = first.freeze()
            self.assertEqual(snapshot.completed_move_count, 3)
            self.assertFalse(snapshot.poisoned)
            self.assertEqual(
                tuple(record.move for record in snapshot.records),
                tuple(harness.runtime_store.list_moves_for_run(harness.run_id)),
            )

    def test_unacknowledged_or_duplicate_prefix_never_enters_effect(self):
        for defect in ("missing", "duplicate", "wrong_type"):
            with self.subTest(defect=defect), _temporary_harness() as harness:
                first = harness.owner

                def read_prefix(first=first, defect=defect, **_):
                    records = tuple(first._records)
                    return {
                        "missing": (),
                        "duplicate": records + records,
                        "wrong_type": list(records),
                    }[defect]

                second = sharing_owner(first, read_prefix)
                invoke(first, harness.facts)
                effects = []
                with self.assertRaises(SequentialMoveLifecycleUnavailable):
                    invoke(second, harness.facts, lambda effects=effects, **_: effects.append(True))
                self.assertEqual(effects, [])
                self.assertEqual(len(harness.runtime_store.list_moves_for_run(harness.run_id)), 1)
                self.assertTrue(second.freeze().poisoned)


class _ObservedProvider:
    def __init__(self, provider):
        self.provider, self.active, self.connections = provider, 0, []

    @contextmanager
    def session(self, **options):
        self.active += 1
        try:
            with self.provider.session(**options) as session:
                self.connections.append(session._connection)
                yield session
        finally:
            self.active -= 1

    @contextmanager
    def phase_session(self, **options):
        self.active += 1
        try:
            with self.provider.phase_session(**options) as owner:
                self.connections.append(owner._session._connection)
                yield owner
        finally:
            self.active -= 1


class _PhasePredicate:
    def __init__(self, storage):
        self.storage, self.phases = storage, []

    def require_callback_admission_in_current_transaction(
        self, *, scope, role, callback_ordinal, storage_phase
    ):
        self.storage.require_phase(storage_phase, scope=scope)
        self.phases.append(storage_phase)
        return 1

    def accept_callback_settlement(self, *, role, callback_ordinal, move):
        self.storage._require_available("callback.settlement.accept")
        return True


class _PhaseFacts(_RoleFacts):
    def __init__(self, storage, *, failure=None):
        super().__init__(storage)
        self.phases = []
        if failure is not None:
            setattr(self, "fail_" + failure, True)

    def _phase(self, phase):
        self.phases.append(phase)
        return super()._phase(phase)


@contextmanager
def logical_owner():
    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
        initialized_home(root)
        harness = cleanup.enter_context(_lifecycle_harness(root))
        history = harness.owner._storage.history
        provider = _ObservedProvider(
            sqlite_storage_provider(root / ".branespace", expected_history=history)
        )
        storage = cleanup.enter_context(closing(RunStorage(provider, history)))
        predicate = _PhasePredicate(storage)
        owner = SequentialAgentMoveLifecycleOwner(
            job=harness.owner._job,
            run=harness.owner._run,
            actor_id=harness.owner._actor_id,
            storage=storage,
            session=predicate,
        )
        yield harness, owner, storage, provider, predicate


class LogicalMoveStorageTests(unittest.TestCase):
    def assert_released(self, storage, provider):
        self.assertIsNone(storage._phase)
        self.assertEqual(provider.active, 0)
        for connection in provider.connections:
            with self.assertRaises((ProgrammingError, TransactionScopeError)):
                connection.execute("SELECT 1")

    def test_failed_receipt_validation_never_replays_or_returns_effect(self):
        for failure, effect_count in (("intent_readback", 0), ("terminal_readback", 1)):
            with self.subTest(failure=failure), logical_owner() as values:
                harness, owner, storage, provider, _ = values
                effects = []

                def effect(effects=effects, **_):
                    effects.append(True)
                    return _completed_effect("synthetic result")

                error = (
                    SequentialMoveOutcomeUnknown
                    if effect_count
                    else SequentialMoveLifecycleUnavailable
                )
                with self.assertRaises(error):
                    invoke(owner, _PhaseFacts(storage, failure=failure), effect)
                self.assertEqual(len(effects), effect_count)
                self.assertEqual(
                    len(harness.runtime_store.list_moves_for_run(harness.run_id)), effect_count
                )
                self.assertEqual(owner.freeze().outcome_unknown, bool(effect_count))
                self.assert_released(storage, provider)


if __name__ == "__main__":
    unittest.main()
