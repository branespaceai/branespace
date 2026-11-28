"""A scoped maintenance phase outside content transactions and before embeddings."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
    MemoryRevectorizeJobAuthorizationState as State,
)
from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
    _Harness,
    _successful_embedding_result,
    provider_context,
)
from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
    _MemoryRevectorizationContextOutcomeUnknown as Unknown,
)
from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
    _MemoryRevectorizationContextUnavailable as Unavailable,
)


class NativePreparationContextTests(unittest.TestCase):
    def confirm(self, harness):
        harness.context.provider_database.with_transaction(harness.confirmation_work)

    def test_preparation_follows_committed_confirmation_and_precedes_model(self):
        calls = []
        harness = _Harness(prepare_generation=lambda: calls.append("prepare"))
        self.confirm(harness)
        harness.context.prepare_generation()
        self.assertEqual(calls, ["prepare"])
        with patch.object(
            provider_context,
            "_invoke_presealed_model_embedding",
            return_value=_successful_embedding_result(1),
        ) as model:
            harness.context.embed_documents(text_inputs=("Synthetic fact",))
        model.assert_called_once()

    def test_missing_preparation_blocks_model_dispatch(self):
        prepare = Mock(return_value=None)
        harness = _Harness(prepare_generation=prepare)
        self.confirm(harness)
        with (
            patch.object(provider_context, "_invoke_presealed_model_embedding") as model,
            self.assertRaises(Unavailable),
        ):
            harness.context.embed_documents(text_inputs=("Synthetic fact",))
        prepare.assert_not_called()
        model.assert_not_called()

    def test_arguments_nested_call_and_cancelled_job_do_not_reach_operator(self):
        for mode in ("argument", "nested", "cancelled", "unconfirmed"):
            with self.subTest(mode=mode):
                prepare = Mock(return_value=None)
                harness = _Harness(prepare_generation=prepare)
                if mode != "unconfirmed":
                    self.confirm(harness)
                if mode == "cancelled":
                    harness.authorization_state = State.CANCEL_REQUESTED
                with self.assertRaises(Unavailable):
                    if mode == "argument":
                        harness.context.prepare_generation(sql="arbitrary")
                    elif mode == "nested":
                        harness.context.provider_database.with_transaction(
                            lambda _, current=harness: current.context.prepare_generation()
                        )
                    else:
                        harness.context.prepare_generation()
                prepare.assert_not_called()

    def test_lost_maintenance_acknowledgement_preserves_unknown_and_blocks_model(self):
        harness = _Harness(prepare_generation=Mock(side_effect=TimeoutError("synthetic")))
        self.confirm(harness)
        with self.assertRaises(Unknown):
            harness.context.prepare_generation()
        self.assertTrue(harness.controller.freeze().outcome_unknown)
        with (
            patch.object(provider_context, "_invoke_presealed_model_embedding") as model,
            self.assertRaises(Unavailable),
        ):
            harness.context.embed_documents(text_inputs=("Synthetic fact",))
        model.assert_not_called()

    def test_cross_thread_and_retained_context_cannot_prepare(self):
        for mode in ("thread", "revoked"):
            with self.subTest(mode=mode):
                prepare = Mock(return_value=None)
                harness = _Harness(prepare_generation=prepare)
                self.confirm(harness)
                if mode == "thread":
                    with ThreadPoolExecutor(max_workers=1) as pool, self.assertRaises(Unavailable):
                        pool.submit(harness.context.prepare_generation).result()
                else:
                    harness.controller.interrupt()
                    with self.assertRaises(Unavailable):
                        harness.context.prepare_generation()
                prepare.assert_not_called()

    def test_interrupted_preparation_cannot_release_success(self):
        harness = None

        def prepare():
            harness.controller.interrupt()

        harness = _Harness(prepare_generation=prepare)
        self.confirm(harness)
        with self.assertRaises(Unavailable):
            harness.context.prepare_generation()
        self.assertTrue(harness.controller.freeze().outcome_unknown)

    def test_index_preparation_must_complete_before_cutover(self):
        build = Mock(return_value=None)
        harness = _Harness(prepare_generation=lambda: None, build_index=build)
        self.confirm(harness)
        harness.context.prepare_generation()
        harness.context.prepare_index()
        harness.context.promote(harness.confirmation_work)
        build.assert_called_once_with()
        self.assertIn("reserve_cutover", harness.events)
        self.assertFalse(harness.controller.freeze().outcome_unknown)

    def test_skipped_index_preparation_cannot_reserve_cutover(self):
        harness = _Harness(prepare_generation=lambda: None)
        self.confirm(harness)
        harness.context.prepare_generation()
        with self.assertRaises(Unavailable):
            harness.context.promote(harness.confirmation_work)
        self.assertNotIn("reserve_cutover", harness.events)
        self.assertEqual(harness.authorization_state, State.ACTIVE)

    def test_lost_index_acknowledgement_cannot_release_promotion(self):
        harness = _Harness(
            prepare_generation=lambda: None,
            build_index=Mock(side_effect=TimeoutError("synthetic index")),
        )
        self.confirm(harness)
        harness.context.prepare_generation()
        with self.assertRaises(Unknown):
            harness.context.prepare_index()
        with self.assertRaises(Unavailable):
            harness.context.promote(harness.confirmation_work)
        snapshot = harness.controller.freeze()
        self.assertTrue(snapshot.outcome_unknown)
        self.assertTrue(snapshot.native_preparation_outcome_unknown)
        self.assertNotIn("reserve_cutover", harness.events)

    def test_uncertain_embedding_does_not_mark_native_preparation_reconcilable(self):
        from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
            _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
            _BoundModelEmbeddingInvocationResult,
        )

        harness = _Harness(prepare_generation=lambda: None, build_index=lambda: None)
        self.confirm(harness)
        harness.context.prepare_generation()
        with (
            patch.object(
                provider_context,
                "_invoke_presealed_model_embedding",
                return_value=_BoundModelEmbeddingInvocationResult(
                    invocation_state="outcome_unknown",
                    invocation_reason=_BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
                    response=None,
                ),
            ),
            self.assertRaises(Unknown),
        ):
            harness.context.embed_documents(text_inputs=("Synthetic fact",))
        snapshot = harness.controller.freeze()
        self.assertTrue(snapshot.outcome_unknown)
        self.assertFalse(snapshot.native_preparation_outcome_unknown)

    def test_precondition_refusal_stays_unavailable_without_outcome_unknown(self):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorPreconditionUnavailable,
        )

        for method, hook in (
            ("prepare_generation", "prepare_generation"),
            ("prepare_index", "build_index"),
        ):
            with self.subTest(method=method):
                kwargs = {
                    "prepare_generation": lambda: None,
                    "build_index": lambda: None,
                }
                kwargs[hook] = Mock(
                    side_effect=MemoryNativeVectorPreconditionUnavailable(
                        "definite pre-DDL refusal"
                    )
                )
                harness = _Harness(**kwargs)
                self.confirm(harness)
                if method == "prepare_index":
                    harness.context.prepare_generation()
                with self.assertRaises(Unavailable):
                    getattr(harness.context, method)()
                snapshot = harness.controller.freeze()
                self.assertEqual(snapshot.failure_state, "unavailable")
                self.assertFalse(snapshot.outcome_unknown)
                self.assertFalse(snapshot.native_preparation_outcome_unknown)
                self.assertFalse(snapshot.native_preparation_readiness_unavailable)

    def test_readiness_unavailable_preserves_outcome_unknown_and_flags_readiness(self):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorReadinessUnavailable,
        )

        harness = _Harness(
            prepare_generation=lambda: None,
            build_index=Mock(
                side_effect=MemoryNativeVectorReadinessUnavailable("readability check timed out")
            ),
        )
        self.confirm(harness)
        harness.context.prepare_generation()
        with self.assertRaises(Unknown):
            harness.context.prepare_index()
        snapshot = harness.controller.freeze()
        self.assertTrue(snapshot.outcome_unknown)
        self.assertTrue(snapshot.native_preparation_outcome_unknown)
        self.assertTrue(snapshot.native_preparation_readiness_unavailable)

        unknown_harness = _Harness(
            prepare_generation=lambda: None,
            build_index=Mock(
                side_effect=MemoryNativeVectorOutcomeUnknown("lost reply", reason="unconfirmed")
            ),
        )
        self.confirm(unknown_harness)
        unknown_harness.context.prepare_generation()
        with self.assertRaises(Unknown):
            unknown_harness.context.prepare_index()
        unknown_snapshot = unknown_harness.controller.freeze()
        self.assertTrue(unknown_snapshot.outcome_unknown)
        self.assertTrue(unknown_snapshot.native_preparation_outcome_unknown)
        self.assertFalse(unknown_snapshot.native_preparation_readiness_unavailable)
