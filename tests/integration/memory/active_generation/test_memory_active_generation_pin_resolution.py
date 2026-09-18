from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON,
    _MemoryActiveGenerationPinQuery,
    _MemoryActiveGenerationPinResolverContext,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryActiveGenerationVectorSpaceMismatch,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _ResolvedMemoryActiveGenerationPin,
    _validate_pin_result,
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _resolve_active_embedding_binding,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _MemoryRuntimeEvidence,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _dependent_selections,
    _model_call_count,
)
from tests.support.memory.operations.operation_plans import _prepare_recall_participant

OPERATION_NONCE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
VECTOR_SPACE_DIGEST = "sha256:" + ("a" * 64)


class _Dictionary(dict):
    pass


class _Text(str):
    pass


class MemoryActiveGenerationPinResolutionTests(unittest.TestCase):
    def test_exact_empty_result_has_no_pin_or_embedding_target(self) -> None:
        resolved = _validate_pin_result(_empty_result())

        self.assertIs(resolved.state, _MemoryActiveGenerationPinState.EMPTY)
        self.assertIsNone(resolved.embedding_provider_id)
        self.assertIsNone(resolved.embedding_model_id)
        self.assertIsNone(resolved.vector_space_digest)
        self.assertIsNone(resolved._active_pin)
        self.assertNotIn("empty", repr(resolved))

    def test_exact_active_result_keeps_one_opaque_revocable_pin(self) -> None:
        raw = _active_result()

        resolved = _validate_pin_result(raw)

        self.assertIs(resolved.state, _MemoryActiveGenerationPinState.ACTIVE)
        self.assertEqual(resolved.embedding_provider_id, "fixture.embedding")
        self.assertEqual(resolved.embedding_model_id, "fixture-model")
        self.assertEqual(resolved.vector_space_digest, VECTOR_SPACE_DIGEST)
        active_pin = resolved._active_pin
        self.assertIsNotNone(active_pin)
        assert active_pin is not None
        self.assertEqual(
            active_pin._reveal_for_same_provider_context(),
            "private-generation-7",
        )
        for representation in (repr(resolved), repr(active_pin)):
            self.assertNotIn("private-generation-7", representation)
            self.assertNotIn("fixture.embedding", representation)
            self.assertNotIn(VECTOR_SPACE_DIGEST, representation)

        active_pin._revoke()

        self._assert_unavailable(active_pin._reveal_for_same_provider_context)

    def test_result_shape_and_every_leaf_type_are_exact(self) -> None:
        invalid_results = (
            _Dictionary(_empty_result()),
            {key: value for key, value in _empty_result().items() if key != "generation_pin"},
            {**_empty_result(), "extra": None},
            {**_empty_result(), "schema_id": _Text(MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID)},
            {**_empty_result(), "schema_id": "memory.active_generation_pin.v2"},
            {**_empty_result(), "state": _Text("empty")},
            {**_empty_result(), "state": "unknown"},
            {**_empty_result(), "generation_pin": "not-empty"},
            {
                **_active_result(),
                "vector_space_schema_id": _Text(MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID),
            },
            {**_active_result(), "vector_space_schema_id": "model.embed.vector_space.v2"},
            {**_active_result(), "generation_pin": _Text("private-generation-7")},
            {**_active_result(), "generation_pin": " private-generation-7"},
            {**_active_result(), "generation_pin": "x" * 1_025},
            {**_active_result(), "embedding_provider_id": _Text("fixture.embedding")},
            {**_active_result(), "embedding_provider_id": "x" * 256},
            {**_active_result(), "embedding_model_id": None},
            {**_active_result(), "vector_space_digest": "sha256:" + ("A" * 64)},
        )

        for raw_result in invalid_results:
            with self.subTest(raw_result_type=type(raw_result), raw_result=raw_result):
                self._assert_unavailable(
                    lambda raw_result=raw_result: _validate_pin_result(raw_result)
                )

    def test_deferred_and_callable_results_are_rejected(self) -> None:
        async def coroutine_result():
            return _empty_result()

        def generator_result():
            yield _empty_result()

        async def async_generator_result():
            yield _empty_result()

        for raw_result in (
            coroutine_result(),
            generator_result(),
            async_generator_result(),
            lambda: _empty_result(),
        ):
            with self.subTest(raw_result_type=type(raw_result)):
                self._assert_unavailable(
                    lambda raw_result=raw_result: _validate_pin_result(raw_result)
                )

    def test_query_context_and_prebinding_selections_are_closed_and_revocable(self) -> None:
        profiles = _profiles()
        query = _MemoryActiveGenerationPinQuery(
            memory_scope_id=profiles[0].memory_scope_id,
            operation_nonce=OPERATION_NONCE,
        )
        recall = _MemoryRecallPrebindingSelection(
            provider_id="fixture.memory.recall",
            participant_ordinal=1,
            participant_required=True,
            memory_scope=profiles[0],
            recipient=profiles[1],
            downstream_flow=profiles[2],
            policy=profiles[3],
            limits=profiles[4],
            dependency_id="fixture.memory.dependencies.recall.v1",
        )
        observe = _MemoryObservePrebindingSelection(
            provider_id="fixture.memory.observe",
            participant_ordinal=2,
            participant_required=False,
            memory_scope=profiles[0],
            recipient=profiles[1],
            downstream_flow=profiles[2],
            policy=profiles[3],
            limits=profiles[4],
            dependency_id="fixture.memory.dependencies.observe.v1",
        )
        database = object()
        context = _MemoryActiveGenerationPinResolverContext(database)

        self.assertEqual(query.operation_nonce, OPERATION_NONCE)
        self.assertEqual(recall.memory_scope, profiles[0])
        self.assertEqual(observe.memory_scope, profiles[0])
        self.assertIs(context.provider_database, database)
        self.assertEqual(
            repr(context),
            "<Memory active-generation pin resolver context>",
        )

        context._revoke()

        self._assert_unavailable(lambda: context.provider_database)
        self._assert_unavailable(
            lambda: replace(recall, participant_ordinal=True),
        )
        self._assert_unavailable(
            lambda: _MemoryActiveGenerationPinQuery(
                memory_scope_id=profiles[0].memory_scope_id,
                operation_nonce=OPERATION_NONCE.upper(),
            )
        )

    def test_active_target_is_independently_resolved_and_requires_exact_vector_space(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _build_dependency_fixture(Path(tmpdir))
            _, recall_selection = _dependent_selections(fixture)
            prepared = _prepare_recall_participant(fixture, recall_selection)
            evidence = _MemoryRuntimeEvidence(
                caller_activation=prepared.caller_activation,
                provider=prepared.provider,
                provider_activation=prepared.provider_activation,
                provider_contract=prepared.provider_contract,
                provider_load_result=prepared.provider_load_result,
                handler=prepared.handler,
            )
            expected = prepared.selection.dependency.query_embedding
            self.assertIsNotNone(expected)
            assert expected is not None
            resolved = _ResolvedMemoryActiveGenerationPin(
                state=_MemoryActiveGenerationPinState.ACTIVE,
                embedding_provider_id=expected.binding.provider_id,
                embedding_model_id=expected.binding.model_id,
                vector_space_digest=expected.binding.vector_space_digest,
                _active_pin=_VolatileMemoryActiveGenerationPin("generation-1"),
            )

            current = _resolve_active_embedding_binding(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                evidence=evidence,
                resolved=resolved,
            )

            self.assertEqual(current, expected.binding)
            self.assertEqual(_model_call_count(model_call_log), 0)

            drifted = replace(
                resolved,
                vector_space_digest="sha256:" + ("b" * 64),
            )
            with self.assertRaises(_MemoryActiveGenerationVectorSpaceMismatch) as raised:
                _resolve_active_embedding_binding(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    evidence=evidence,
                    resolved=drifted,
                )
            self.assertEqual(
                str(raised.exception),
                MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON,
            )
            self.assertNotIn(resolved.vector_space_digest, str(raised.exception))
            self.assertNotIn(drifted.vector_space_digest, str(raised.exception))
            self.assertEqual(_model_call_count(model_call_log), 0)

    def _assert_unavailable(self, action) -> None:
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised:
            action()
        self.assertEqual(str(raised.exception), MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)


def _empty_result() -> dict[str, object]:
    return {
        "schema_id": MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
        "state": "empty",
        "generation_pin": None,
        "embedding_provider_id": None,
        "embedding_model_id": None,
        "vector_space_schema_id": None,
        "vector_space_digest": None,
    }


def _active_result() -> dict[str, object]:
    return {
        "schema_id": MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID,
        "state": "active",
        "generation_pin": "private-generation-7",
        "embedding_provider_id": "fixture.embedding",
        "embedding_model_id": "fixture-model",
        "vector_space_schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
        "vector_space_digest": VECTOR_SPACE_DIGEST,
    }


def _profiles() -> tuple[
    MemoryScopeProfile,
    MemoryRecipientProfile,
    MemoryDownstreamFlowProfile,
    MemoryPolicyProfile,
    MemoryLimitsProfile,
]:
    return (
        MemoryScopeProfile("fixture.memory.scope.v1"),
        MemoryRecipientProfile("fixture.memory.recipient.v1"),
        MemoryDownstreamFlowProfile("fixture.memory.flow.v1"),
        MemoryPolicyProfile("fixture.memory.policy.v1"),
        MemoryLimitsProfile("fixture.memory.limits.v1"),
    )


if __name__ == "__main__":
    unittest.main()
