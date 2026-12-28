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
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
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
        from branespace.data_layer.common.sequential.challenge_records import CHALLENGE_COLUMNS
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.oracle.governance.identity.current import (
            current_identity_query_parts,
        )
        from branespace.data_layer.oracle.governance.identity.ownership import _FACT_COLUMNS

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
