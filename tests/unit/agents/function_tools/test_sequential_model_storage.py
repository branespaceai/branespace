"""Actual sequential model facts use explicit phases around one mounted effect."""

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model import facts
from branespace.app.services.agents.runs.sequential.callbacks.model.callback import (
    SequentialAgentModelCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.execution.test_model_callback import (
    _layout,
    _model_harness,
)


class _PhasePredicate:
    """Authority fixture; each callback still proves its actual storage custody."""

    def __init__(self, storage):
        self.storage = storage

    def require_callback_admission_in_current_transaction(self, *, scope, storage_phase, **_values):
        self.storage.require_phase(storage_phase, scope=scope)
        return 1

    def accept_callback_settlement(self, **_values):
        self.storage._require_available("callback.settlement.accept")
        return True

    def model_effect_currentness(self, *, storage_phase, **_values):
        self.storage.require_phase(storage_phase, scope=None)
        return None


class SequentialModelStorageTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.h = self.enterContext(_model_harness(root))
        self.provider = self.h.callback._storage.provider
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            run = session.runtime.get_run(self.h.run_id)
            job = session.runtime.get_job(run.job_id)
        self.storage = RunStorage(self.provider, history)
        self.addCleanup(self.storage.close)
        predicate = _PhasePredicate(self.storage)
        self.owner = SequentialAgentMoveLifecycleOwner(
            job=job,
            run=run,
            actor_id=self.h.callback._identity.agent_provider_plugin_id,
            storage=self.storage,
            session=predicate,
        )
        self.ledgers = []
        self.callback = SequentialAgentModelCallback(
            identity=self.h.callback._identity,
            custody=self.h.callback._custody,
            session=predicate,
            lifecycle=self.owner,
            storage=self.storage,
            ledger_for_phase=self.ledger,
        )

    def ledger(self, phase):
        ledger = SequentialAgentModelFactLedgerAdapter(storage_phase=phase)
        self.ledgers.append((phase, ledger))
        return ledger

    def assert_released(self):
        self.assertIsNone(self.storage._phase)
        self.assertEqual(self.provider.connection_owner.state().active, 0)
        for phase, ledger in self.ledgers:
            with self.assertRaises(TransactionScopeError):
                ledger.get_event("retired")
            with self.assertRaises(TransactionScopeError):
                phase.require()

    def test_model_start_shares_the_move_claim_without_a_revision_preflight(self):
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        starts, reads = [], []
        append, read = SQLiteEventStore.append, RunStorage.read

        def observed_append(store, **values):
            if values["event_type"] == MODEL_INVOCATION_STARTED_EVENT_TYPE:
                phase = self.storage._phase
                starts.append(None if phase is None else phase.operation)
            return append(store, **values)

        def observed_read(owner, operation):
            reads.append(operation)
            return read(owner, operation)

        with (
            patch.object(SQLiteEventStore, "append", observed_append),
            patch.object(RunStorage, "read", observed_read),
        ):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(starts, ["move.intent"])
        self.assertNotIn("sequential_model_delegation", reads)
        self.assertEqual(self.h.provider_call_count, 1)
        self.assert_released()

    def test_actual_model_dispatch_has_no_lease_and_both_fact_writers_retire(self):
        invoke = facts._invoke_typed_model_inference_provider
        observed = []

        def effect(*args, **kwargs):
            self.assert_released()
            observed.append(True)
            return invoke(*args, **kwargs)

        with patch.object(facts, "_invoke_typed_model_inference_provider", side_effect=effect):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(observed, [True])
        self.assertIs(self.callback.terminal_move.state, MoveState.COMPLETED)
        self.assertEqual(
            [phase.operation for phase, _ in self.ledgers],
            ["move.intent", "move.intent", "move.terminal", "move.terminal"],
        )
        self.assertIs(self.ledgers[0][0], self.ledgers[1][0])
        self.assertIs(self.ledgers[2][0], self.ledgers[3][0])
        self.assertIsNot(self.ledgers[0][0], self.ledgers[2][0])
        self.assert_released()

    def test_lost_claim_acknowledgement_blocks_dispatch_without_replaying_the_start(self):
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        write = RunStorage.write
        acknowledgements = []

        @contextmanager
        def lost_ack(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if operation == "move.intent":
                acknowledgements.append(operation)
                raise TransactionCommitOutcomeUnknownError("lost claim acknowledgement")

        with (
            patch.object(RunStorage, "write", lost_ack),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(acknowledgements, ["move.intent"])
        self.assertEqual(self.h.provider_call_count, 0)
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertIs(move.state, MoveState.RUNNING)
        starts = self.h.events.list_events_by_type(
            event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,)
        )
        self.assertEqual(len(starts), 1)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(self.h.provider_call_count, 0)
        self.assertEqual(
            self.h.events.list_events_by_type(event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,)),
            starts,
        )
        self.assert_released()

    def test_retired_ledger_cannot_be_rebound_to_another_native_phase(self):
        with self.storage.read("test_old_ledger") as phase:
            old = self.ledger(phase)
        self.callback._ledger_for_phase = lambda _: old
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(self.h.provider_call_count, 0)
        self.assertEqual(self.h.runtime_store.list_moves_for_run(self.h.run_id), ())
        self.assert_released()

    def test_phase_ledger_rejects_a_relation_writer_from_a_retired_session(self):
        with self.storage.read("first.ledger") as phase:
            retired_writer = phase.session.brane_commands
        with self.storage.read("second.ledger") as phase:
            ledger = self.ledger(phase)
            with (
                patch.object(ledger, "_relation_writer", retired_writer),
                self.assertRaisesRegex(ValueError, "participants differ"),
            ):
                ledger.get_event("foreign-participant")
        self.assert_released()

    def test_model_ledger_requires_a_live_run_phase(self):
        with self.assertRaisesRegex(TypeError, "active Run storage phase"):
            SequentialAgentModelFactLedgerAdapter(storage_phase=self.provider)
        with self.storage.read("ledger.capture") as phase:
            retired = phase
        with self.assertRaises(TransactionScopeError):
            SequentialAgentModelFactLedgerAdapter(storage_phase=retired)
        self.assert_released()

    def test_terminal_validation_failure_rolls_back_and_suppresses_effect_replay(self):
        validate = facts.SequentialModelMoveFacts.require_model_inference_terminal_readback
        injected = []

        def fail(owner, *args, **kwargs):
            validate(owner, *args, **kwargs)
            injected.append(True)
            raise RuntimeError("terminal validation unavailable")

        with (
            patch.object(
                facts.SequentialModelMoveFacts, "require_model_inference_terminal_readback", fail
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(injected, [True])
        self.assertEqual(self.h.provider_call_count, 1)
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertIs(move.state, MoveState.RUNNING)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.callback.invoke(layout=_layout(), generation={})
        self.assertEqual(self.h.provider_call_count, 1)
        self.assert_released()
