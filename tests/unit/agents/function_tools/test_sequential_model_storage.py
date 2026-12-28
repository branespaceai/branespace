"""Actual sequential model facts use explicit phases around one mounted effect."""

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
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
