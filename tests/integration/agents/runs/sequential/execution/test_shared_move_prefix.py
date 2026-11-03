"""Acknowledged serial composition across separately owned callback services."""

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import ProgrammingError
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _completed_effect,
    _lifecycle_harness,
    _move_metadata,
    _RoleFacts,
)
from tests.support.substrate.home import initialized_home, sqlite_session, sqlite_storage_provider


def sharing_owner(original, read_prefix):
    return SequentialAgentMoveLifecycleOwner(
        job=original._job,
        run=original._run,
        actor_id=original._actor_id,
        runtime_store=original._runtime_store,
        runtime=original._runtime,
        transactions=original._transactions,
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
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            first = harness.owner
            second = sharing_owner(first, lambda: tuple(first._records))
            invoke(first, harness.facts)
            result = invoke(second, harness.facts)
            self.assertEqual(result.move.sequence, 2)
            first._read_acknowledged_prefix = lambda: tuple(second._records)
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
            with (
                self.subTest(defect=defect),
                tempfile.TemporaryDirectory() as tmp,
                _lifecycle_harness(Path(tmp)) as harness,
            ):
                first = harness.owner

                def read_prefix(first=first, defect=defect):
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

    def test_previously_consumed_prefix_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            first = harness.owner
            second = sharing_owner(first, lambda: tuple(first._records))
            invoke(first, harness.facts)
            invoke(second, harness.facts)
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                invoke(second, harness.facts)
            self.assertEqual(len(harness.runtime_store.list_moves_for_run(harness.run_id)), 2)
            self.assertTrue(second.freeze().poisoned)

    def test_cancellation_does_not_consult_prefix_or_enter_another_effect(self):
        with tempfile.TemporaryDirectory() as tmp, _lifecycle_harness(Path(tmp)) as harness:
            reads = []
            second = sharing_owner(harness.owner, lambda: reads.append(True))
            second.revoke_for_cancellation()
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                invoke(second, harness.facts)
            self.assertEqual(reads, [])
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())
            self.assertTrue(second.freeze().cancellation_revoked)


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


class _PhasePredicate:
    def __init__(self, storage):
        self.storage, self.phases = storage, []

    def require_callback_admission_in_current_transaction(
        self, *, scope, role, callback_ordinal, storage_phase
    ):
        self.storage.require_phase(storage_phase, scope=scope)
        self.phases.append(storage_phase)
        return 1

    def callback_delivery_is_current(self, *, role, callback_ordinal, move_id, storage_phase):
        self.storage.require_phase(storage_phase, scope=None)
        self.phases.append(storage_phase)
        return True


class _PhaseFacts:
    def __init__(self, storage, *, failure=None):
        self.storage, self.failure, self.phases = storage, failure, []

    def _facts(self, storage_phase, operation):
        self.storage.require_phase(storage_phase)
        self.phases.append(storage_phase)
        session = storage_phase.session
        facts = _RoleFacts(
            transactions=session.transactions,
            events=session.events,
            relations=session.relations,
            branes=BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            ),
        )
        if self.failure == operation:
            setattr(facts, "fail_" + operation, True)
        return facts

    def append_model_inference_intent_in_current_transaction(self, *, storage_phase, **values):
        return self._facts(
            storage_phase, "intent_body"
        ).append_model_inference_intent_in_current_transaction(**values)

    def require_model_inference_intent_readback(self, *, storage_phase, **values):
        self._facts(storage_phase, "intent_readback").require_model_inference_intent_readback(
            **values
        )

    def append_model_inference_terminal_in_current_transaction(self, *, storage_phase, **values):
        return self._facts(
            storage_phase, "terminal_body"
        ).append_model_inference_terminal_in_current_transaction(**values)

    def require_model_inference_terminal_readback(self, *, storage_phase, **values):
        self._facts(storage_phase, "terminal_readback").require_model_inference_terminal_readback(
            **values
        )


@contextmanager
def logical_owner(root):
    initialized_home(root)
    with _lifecycle_harness(root) as harness:
        session = sqlite_session(harness.connection, harness.owner._transactions)
        with session.read_snapshot():
            history = session.history.current()
        provider = _ObservedProvider(
            sqlite_storage_provider(root / ".branespace", expected_history=history)
        )
        storage = RunStorage(provider, history)
        predicate = _PhasePredicate(storage)
        try:
            owner = SequentialAgentMoveLifecycleOwner(
                job=harness.owner._job,
                run=harness.owner._run,
                actor_id=harness.owner._actor_id,
                storage=storage,
                session=predicate,
            )
            yield harness, owner, storage, provider, predicate
        finally:
            storage.close()


class LogicalMoveStorageTests(unittest.TestCase):
    def assert_released(self, storage, provider):
        self.assertIsNone(storage._phase)
        self.assertEqual(provider.active, 0)
        for connection in provider.connections:
            with self.assertRaises(ProgrammingError):
                connection.execute("SELECT 1")

    def test_physical_sessions_close_before_effect_and_each_readback_is_fresh(self):
        with tempfile.TemporaryDirectory() as tmp, logical_owner(Path(tmp)) as values:
            harness, owner, storage, provider, predicate = values
            facts, effects, prefixes = _PhaseFacts(storage), [], []

            def prefix(*, storage_phase):
                storage.require_phase(storage_phase, scope=None)
                prefixes.append(storage_phase)
                return tuple(owner._records)

            owner._read_acknowledged_prefix = prefix

            def effect(**_):
                self.assert_released(storage, provider)
                effects.append(True)
                return _completed_effect("synthetic result")

            result = invoke(owner, facts, effect)
            self.assertEqual(result.move.sequence, 1)
            self.assertEqual(effects, [True])
            self.assert_released(storage, provider)
            self.assertEqual(len({id(phase) for phase in facts.phases}), 4)
            for phase in (*facts.phases, *predicate.phases, *prefixes):
                with self.assertRaises(TransactionScopeError):
                    phase.require()
            self.assertFalse(owner.freeze().outcome_unknown)
            self.assertEqual(harness.runtime_store.get_move(result.move.id), result.move)

    def test_proved_t1_rollback_rejects_without_effect_or_uncertainty(self):
        with tempfile.TemporaryDirectory() as tmp, logical_owner(Path(tmp)) as values:
            harness, owner, storage, provider, _ = values
            effects = []
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                invoke(
                    owner,
                    _PhaseFacts(storage, failure="intent_body"),
                    lambda **_: effects.append(True),
                )
            self.assertEqual(effects, [])
            self.assertEqual(harness.runtime_store.list_moves_for_run(harness.run_id), ())
            self.assertFalse(owner.freeze().outcome_unknown)
            self.assert_released(storage, provider)

    def test_missing_rollback_receipt_preserves_uncertainty(self):
        with tempfile.TemporaryDirectory() as tmp, logical_owner(Path(tmp)) as values:
            _, owner, storage, provider, _ = values
            with (
                patch.object(SQLiteUnitOfWork, "require_rolled_back", side_effect=RuntimeError),
                self.assertRaises(SequentialMoveOutcomeUnknown),
            ):
                invoke(owner, _PhaseFacts(storage, failure="intent_body"))
            self.assertTrue(owner.freeze().outcome_unknown)
            self.assert_released(storage, provider)

    def test_failed_strict_readback_never_replays_or_returns_effect(self):
        for failure, effect_count in (("intent_readback", 0), ("terminal_readback", 1)):
            with (
                self.subTest(failure=failure),
                tempfile.TemporaryDirectory() as tmp,
                logical_owner(Path(tmp)) as values,
            ):
                harness, owner, storage, provider, _ = values
                effects = []

                def effect(effects=effects, **_):
                    effects.append(True)
                    return _completed_effect("synthetic result")

                with self.assertRaises(SequentialMoveOutcomeUnknown):
                    invoke(owner, _PhaseFacts(storage, failure=failure), effect)
                self.assertEqual(len(effects), effect_count)
                self.assertEqual(len(harness.runtime_store.list_moves_for_run(harness.run_id)), 1)
                self.assertTrue(owner.freeze().outcome_unknown)
                self.assert_released(storage, provider)


if __name__ == "__main__":
    unittest.main()
