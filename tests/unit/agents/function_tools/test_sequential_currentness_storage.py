"""Classic sequential currentness joins exact phases and releases each native lease."""

import importlib.util
import unittest
from contextlib import contextmanager
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _compose_sequential_agent_run_cancellation,
    _live_cancellation_session,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _currentness_harness,
)


class InvocationQueryShapeTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires optional Oracle driver")
    def test_oracle_move_prefix_bounds_reuse_one_complete_query_shape(self):
        from branespace.data_layer.common.agent_custody.currentness.invocation_parts import (
            MAXIMUM_ROWS,
            invocation_parts,
        )
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.oracle.governance.identity.current import (
            current_identity_query_parts,
        )
        from branespace.data_layer.oracle.governance.identity.ownership import _FACT_COLUMNS
        from branespace.data_layer.oracle.sequential.challenge_records import CHALLENGE_COLUMNS

        request = SimpleNamespace(
            job_id="11111111-1111-4111-8111-111111111111",
            run_id="22222222-2222-4222-8222-222222222222",
            delegation_id="33333333-3333-4333-8333-333333333333",
            turn_id="44444444-4444-4444-8444-444444444444",
            conversation_id="55555555-5555-4555-8555-555555555555",
            accepted_event_sequence=10,
        )
        shapes = set()
        bounds = set()
        for limit in (1, 2, 3, 10, 100):
            request.prefix_read_limit = limit
            parts = invocation_parts(
                request,
                dialect="oracle",
                identity_parts=current_identity_query_parts,
                challenge_fields=CHALLENGE_COLUMNS,
                ownership_columns=_FACT_COLUMNS,
                parents_request=request,
            )
            sql, parameters = statement(
                parts,
                dialect="oracle",
                maximum_rows=MAXIMUM_ROWS + limit + 1,
            )
            shapes.add(sql)
            bounds.add((parameters["currentness_move_limit"], parameters["closed_maximum_rows"]))
        self.assertEqual(len(shapes), 1)
        self.assertEqual(bounds, {(n, MAXIMUM_ROWS + n + 2) for n in (1, 2, 3, 10, 100)})


class SequentialCurrentnessStorageTests(unittest.TestCase):
    def setUp(self):
        self.h = self.enterContext(_currentness_harness())
        self.provider = self.h.claim._storage_provider
        self.storage = RunStorage(self.provider, self.h.claim._history)
        self.addCleanup(self.storage.close)
        self.opened = self.active = 0

        def counter(original):
            @contextmanager
            def counted(provider, *args, **kwargs):
                self.opened += 1
                self.active += 1
                try:
                    with original(provider, *args, **kwargs) as session:
                        yield session
                finally:
                    self.active -= 1

            return counted

        for method in ("session", "phase_session"):
            self.enterContext(
                patch.object(
                    type(self.provider), method, counter(getattr(type(self.provider), method))
                )
            )
        # This slice proves durable acquisition and phase affinity. Mounted
        # plugin/resource revalidation has its own real-interface fixture.
        self.enterContext(
            patch.object(
                type(self.h.custody),
                "_inspect_full_composition",
                side_effect=lambda *, durable, **_: durable,
            )
        )

    def runtime(self, phase):
        return phase.session.runtime_commands

    def running_move(self, phase):
        runtime = self.runtime(phase)
        move = runtime.create_move_in_current_transaction(
            scope=phase.scope,
            run_id=self.h.claim.run.id,
            move_type=SequentialMoveRole.MODEL_INFERENCE.move_type,
            payload={"schema_id": "fixture.model.intent.v1"},
            actor_id=self.h.claim.binding.payload["agent_provider_plugin_id"],
        )
        return runtime.transition_move_in_current_transaction(
            scope=phase.scope,
            move_id=move.id,
            state=MoveState.RUNNING,
            actor_id=self.h.claim.binding.payload["agent_provider_plugin_id"],
        )

    def effect_arguments(self, move):
        return dict(
            run_id=self.h.claim.run.id,
            move_id=move.id,
            callback_ordinal=1,
            binding_digest=self.h.claim.binding.digest,
            worker_generation_id=self.h.custody.worker_generation_id,
        )

    def test_native_effect_owner_acquires_and_retires_its_exact_read(self):
        phases = []

        def durable(**values):
            phase = values["storage_phase"]
            self.storage.require_phase(phase, scope=None)
            self.assertEqual(self.active, 1)
            phases.append(phase)
            return SEQUENTIAL_EXECUTION_CURRENT

        with (
            patch.object(self.h.custody, "_image_generation", object()),
            patch(
                "branespace.app.services.agents.runs.sequential.execution.currentness.currentness."
                "_inspect_native_tool_effect_durable_currentness",
                side_effect=durable,
            ),
        ):
            result = self.h.custody.native_tool_effect_currentness(
                storage=self.storage,
                role=SequentialMoveRole.IMAGE_GENERATION,
                **self.effect_arguments(SimpleNamespace(id="fixture.native.move")),
            )
        self.assertIsNone(result)
        self.assertEqual((self.opened, self.active, len(phases)), (1, 0, 1))
        self.assertIsNone(self.storage._phase)
        with self.assertRaises(TransactionScopeError):
            self.storage.require_phase(phases[0])

    def test_native_effect_refuses_foreign_or_already_active_owner(self):
        foreign = RunStorage(
            SimpleNamespace(
                session=self.provider.session, phase_session=self.provider.phase_session
            ),
            self.storage.history,
        )
        self.addCleanup(foreign.close)
        arguments = self.effect_arguments(SimpleNamespace(id="fixture.native.move"))
        with patch.object(self.h.custody, "_image_generation", object()):
            self.assertEqual(
                self.h.custody.native_tool_effect_currentness(
                    storage=foreign,
                    role=SequentialMoveRole.IMAGE_GENERATION,
                    **arguments,
                ),
                "outcome_unknown",
            )
            self.assertEqual((self.opened, self.active), (0, 0))
            with self.storage.read("fixture.active.native.owner"):
                self.assertEqual(
                    self.h.custody.native_tool_effect_currentness(
                        storage=self.storage,
                        role=SequentialMoveRole.IMAGE_GENERATION,
                        **arguments,
                    ),
                    "outcome_unknown",
                )
                self.assertEqual((self.opened, self.active), (1, 1))
        self.assertEqual(self.active, 0)

    def test_committed_handoff_is_local_and_actual_frame_owns_its_phase(self):
        predicate = self.h.claim.bind_move_session_predicate(
            storage=self.storage, currentness=self.h.custody
        )
        self.assertEqual((self.opened, self.active), (1, 0))
        with self.storage.write("fixture.admission") as phase:
            revision = predicate.require_callback_admission_in_current_transaction(
                scope=phase.scope,
                storage_phase=phase,
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=1,
            )
            self.assertEqual(revision, self.h.claim.delegation.revision)
            move = self.running_move(phase)
            self.assertEqual((self.opened, self.active), (2, 1))
        self.assertEqual(self.active, 0)
        with self.storage.read("fixture.effect_fence") as phase:
            self.assertIsNone(
                self.h.custody.model_effect_currentness(
                    **self.effect_arguments(move), storage_phase=phase
                )
            )
            self.assertEqual((self.opened, self.active), (3, 1))
        self.assertEqual(self.active, 0)
        with self.storage.write("fixture.terminal") as phase:
            move = self.runtime(phase).transition_move_in_current_transaction(
                scope=phase.scope,
                move_id=move.id,
                state=MoveState.COMPLETED,
                actor_id=self.h.claim.binding.payload["agent_provider_plugin_id"],
            )
            with self.assertRaises(TransactionScopeError):
                predicate.accept_callback_settlement(
                    role=SequentialMoveRole.MODEL_INFERENCE,
                    callback_ordinal=1,
                    move=move,
                )
        self.assertTrue(
            predicate.accept_callback_settlement(
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=1,
                move=move,
            )
        )
        self.assertEqual((self.opened, self.active), (4, 0))
        self.assertTrue(
            predicate.frame_delivery_is_current(
                role=SequentialMoveRole.MODEL_INFERENCE, callback_ordinal=1
            )
        )
        self.assertEqual((self.opened, self.active), (5, 0))
        self.assertFalse(
            predicate.accept_callback_settlement(
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=1,
                move=move,
            )
        )

    def test_effect_read_observes_revocation_and_does_not_retain_its_session(self):
        with self.storage.write("fixture.running") as phase:
            move = self.running_move(phase)
        with self.storage.read("fixture.effect") as phase:
            self.assertIsNone(
                self.h.custody.model_effect_currentness(
                    **self.effect_arguments(move),
                    storage_phase=phase,
                )
            )
        self.assertEqual((self.opened, self.active), (2, 0))
        with self.storage.write("fixture.revocation") as phase:
            original = self.h.claim.delegation
            phase.session.sequential_delegations.compare_and_set(
                scope=phase.scope,
                expected_revision=original.revision,
                expected_state=original.state,
                replacement=revoke_sequential_run_delegation(
                    original, transitioned_at="2026-08-01T12:00:03Z"
                ),
            )
        with self.storage.read("fixture.revoked_effect") as phase:
            self.assertEqual(
                self.h.custody.model_effect_currentness(
                    **self.effect_arguments(move),
                    storage_phase=phase,
                ),
                "cancelled",
            )
        self.assertEqual((self.opened, self.active), (4, 0))

    def test_predicate_rejects_foreign_expired_and_wrong_scope_phases(self):
        predicate = self.h.claim.bind_move_session_predicate(
            storage=self.storage, currentness=self.h.custody
        )
        foreign = RunStorage(self.provider, self.storage.history)
        self.addCleanup(foreign.close)
        with (
            self.storage.read("fixture.retired") as retired,
            self.assertRaises(TransactionScopeError),
        ):
            predicate.require_callback_admission_in_current_transaction(
                scope=None,
                storage_phase=retired,
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=1,
            )
        with foreign.write("fixture.foreign") as phase:
            for candidate in (retired, phase, None):
                with self.subTest(candidate=candidate), self.assertRaises(TransactionScopeError):
                    predicate.require_callback_admission_in_current_transaction(
                        scope=phase.scope,
                        storage_phase=candidate,
                        role=SequentialMoveRole.MODEL_INFERENCE,
                        callback_ordinal=1,
                    )
        with self.storage.write("fixture.scope") as phase, self.assertRaises(TransactionScopeError):
            predicate.require_callback_admission_in_current_transaction(
                scope=TransactionScope(),
                storage_phase=phase,
                role=SequentialMoveRole.MODEL_INFERENCE,
                callback_ordinal=1,
            )
        self.assertEqual(self.active, 0)

    def test_cancellation_context_holds_no_lease_and_joins_one_writer(self):
        with _live_cancellation_session(self.h.custody) as storage:
            self.assertIs(storage.provider, self.provider)
            self.assertEqual(storage.history, self.storage.history)
            self.assertEqual((self.opened, self.active), (0, 0))
            coordinator = _compose_sequential_agent_run_cancellation(
                currentness=self.h.custody, storage=storage
            )
            self.assertIs(coordinator._storage, storage)
            with storage.write("fixture.cancellation") as phase:
                result = self.h.custody.inspect_lifecycle_currentness(
                    phase=SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
                    job=self.h.claim.job,
                    run=self.h.claim.run,
                    delegation=self.h.claim.delegation,
                    transaction_scope=phase.scope,
                    storage_phase=phase,
                )
                self.assertIs(result, SEQUENTIAL_EXECUTION_CURRENT)
                self.assertEqual((self.opened, self.active), (1, 1))
                self.assertIs(
                    self.h.custody.inspect_lifecycle_currentness(
                        phase=SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
                        job=self.h.claim.job,
                        run=self.h.claim.run,
                        delegation=self.h.claim.delegation,
                        transaction_scope=TransactionScope(),
                        storage_phase=phase,
                    ),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
            self.assertEqual(self.active, 0)

    def test_currentness_refuses_substituted_provider_retired_and_foreign_thread_phases(self):
        replacement = RunStorage(
            SimpleNamespace(
                session=self.provider.session, phase_session=self.provider.phase_session
            ),
            self.storage.history,
        )
        self.addCleanup(replacement.close)
        with self.assertRaisesRegex(TypeError, "storage owner"):
            self.h.claim.bind_move_session_predicate(
                storage=replacement, currentness=self.h.custody
            )
        arguments = dict(
            phase=SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
            job=self.h.claim.job,
            run=self.h.claim.run,
            delegation=self.h.claim.delegation,
            transaction_scope=None,
        )
        with replacement.read("fixture.substituted") as other:
            self.assertIs(
                self.h.custody.inspect_lifecycle_currentness(**arguments, storage_phase=other),
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            )
        with self.storage.read("fixture.thread") as phase:
            results = []
            worker = Thread(
                target=lambda: results.append(
                    self.h.custody.inspect_lifecycle_currentness(**arguments, storage_phase=phase)
                )
            )
            worker.start()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results, [SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE])
        self.assertIs(
            self.h.custody.inspect_lifecycle_currentness(**arguments, storage_phase=phase),
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        )
        self.assertEqual(self.active, 0)
