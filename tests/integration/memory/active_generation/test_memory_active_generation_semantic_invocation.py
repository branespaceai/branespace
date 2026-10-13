from __future__ import annotations

import asyncio
import builtins
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_contracts.active_generation_pin_values as pin_values
import branespace.app.services.memory.operation_invocations.observe_context as observe_invocations_observe_context_1
import branespace.app.services.memory.operation_invocations.observe_execution as observe_invocations_observe_execution_2
import branespace.app.services.memory.operation_invocations.recall_context as recall_invocations_recall_context_1
import branespace.app.services.memory.operation_invocations.recall_execution as recall_invocations_recall_execution_2
import branespace.app.services.memory.operation_invocations.recall_outcomes as recall_invocations_recall_outcomes_3
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveContextUnavailable,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _MemoryRecallContextUnavailable,
)
from branespace.app.services.models.inference import bound_invocations
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory import memory_operations as memory_contracts
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference import ModelInferenceResponse
from tests.support.memory.providers import plugin as pin_fixtures
from tests.support.memory.providers.active_generation import (
    _FIRST_GENERATION_PIN,
    _PROMPT_SENTINEL,
    _RECALLED_SENTINEL,
    _build_fixture,
    _Fixture,
    _grant_embedding,
    _grant_observe,
    _grant_recall,
    _handler_calls,
    _memory_events,
    _model_calls,
    _only_handler_call,
    _set_mode,
)
from tests.support.substrate.home import sqlite_storage_provider

_COMPETING_GENERATION_PIN = "fixture-private-competing-generation-3e8c"


class MemoryActiveGenerationSemanticInvocationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.base.mounted_runtime.stop()))
        self.addCleanup(self._clear_retained_generation)

    def test_empty_recall_records_valid_empty_without_disclosing_input_or_touching_semantics(
        self,
    ) -> None:
        materialized = self._materialize_recall(pin_fixtures.EMPTY_SCOPE_ID)
        _grant_recall(self.fixture, materialized)

        with (
            patch.object(
                recall_invocations_recall_outcomes_3,
                "_host_authored_request",
                side_effect=AssertionError("empty Recall must not construct a semantic request"),
            ) as build_request,
            patch.object(
                recall_invocations_recall_execution_2,
                "_prepare_memory_recall_database_facet",
                side_effect=AssertionError("empty Recall must not open its ordinary database"),
            ) as prepare_database,
            patch.object(
                recall_invocations_recall_context_1,
                "_invoke_presealed_model_embedding",
                side_effect=AssertionError("empty Recall must not embed"),
            ) as invoke_embedding,
        ):
            result = _invoke_recall(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), memory_contracts.MemoryRecallResponse)
        assert result.response is not None
        self.assertEqual(result.response.text_items, ())
        build_request.assert_not_called()
        prepare_database.assert_not_called()
        invoke_embedding.assert_not_called()
        self.assertEqual(_handler_calls(self.fixture), ())
        self.assertEqual(_model_calls(self.fixture), ())
        self.assertIsNone(materialized._active_pin)

        events = _memory_events(self.fixture)
        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            ),
        )
        self.assertEqual(events[-1].payload["outcome_state"], "success")
        self.assertEqual(events[-1].payload["recall_item_count"], 0)
        self.assertNotIn(
            _PROMPT_SENTINEL.encode(),
            database_path(self.fixture.app_home).read_bytes(),
        )
        self.assertNotIn(_PROMPT_SENTINEL, repr(result))

    def test_active_recall_confirms_then_embeds_then_confirms_and_is_one_shot(
        self,
    ) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_recall(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_recall(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "active_recall_success")

        result = _invoke_recall(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), memory_contracts.MemoryRecallResponse)
        assert result.response is not None
        self.assertEqual(result.response.text_items, (_RECALLED_SENTINEL,))
        self.assertEqual(len(_model_calls(self.fixture)), 1)
        call = _only_handler_call(self.fixture)
        self.assertEqual(call["operation"], "recall")
        self.assertEqual(call["generation_state"], "active")
        self.assertIsNone(call["desired_embedding_settings_revision"])
        self.assertEqual(
            call["phases"],
            ["confirmed_before_embedding", "embedded", "confirmed_before_reveal"],
        )

        retained = _retained_generation(self.fixture)
        self.assertNotIn(pin_fixtures.GENERATION_PIN, repr(retained))
        with self.assertRaises(_MemoryRecallContextUnavailable):
            _ = retained.state
        with self.assertRaises(_MemoryRecallContextUnavailable):
            retained.confirm_current(**_active_generation_arguments(self.fixture))
        assert materialized._active_pin is not None
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()

        calls_before_reuse = _handler_calls(self.fixture)
        model_calls_before_reuse = _model_calls(self.fixture)
        reused = _invoke_recall(self.fixture, materialized)
        self.assertEqual(reused.invocation_state, "unavailable")
        self.assertIsNone(reused.response)
        self.assertEqual(_handler_calls(self.fixture), calls_before_reuse)
        self.assertEqual(_model_calls(self.fixture), model_calls_before_reuse)
        self.assertNotIn(pin_fixtures.GENERATION_PIN, repr(result))
        self.assertTrue(
            all(
                pin_fixtures.GENERATION_PIN not in repr(dict(event.payload))
                for event in _memory_events(self.fixture)
            )
        )

    def test_caught_active_recall_mismatch_is_sticky_and_blocks_embedding(self) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_recall(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_recall(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "active_recall_mismatch_caught")

        result = _invoke_recall(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.response)
        self.assertEqual(_model_calls(self.fixture), ())
        self.assertEqual(
            _only_handler_call(self.fixture)["phases"],
            ["mismatch_caught"],
        )
        assert materialized._active_pin is not None
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()

    def test_recall_handler_base_exception_propagates_after_every_facade_is_revoked(
        self,
    ) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_recall(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_recall(self.fixture, materialized)
        _set_mode(self.fixture, "active_recall_base_exception")

        with self.assertRaises(BaseException) as raised:
            _invoke_recall(self.fixture, materialized)

        self.assertEqual(type(raised.exception).__name__, "FixtureSemanticInterrupt")
        self.assertEqual(str(raised.exception), "fixture semantic interrupt")
        retained_generation = _retained_generation(self.fixture)
        with self.assertRaises(_MemoryRecallContextUnavailable):
            _ = retained_generation.state
        with self.assertRaises(_MemoryRecallContextUnavailable):
            _retained_database(self.fixture).with_transaction(lambda _database: None)
        assert materialized._active_pin is not None
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._claim._claim_for_semantic_invocation()

        calls_before_reuse = _handler_calls(self.fixture)
        reused = _invoke_recall(self.fixture, materialized)
        self.assertEqual(reused.invocation_state, "unavailable")
        self.assertIsNone(reused.response)
        self.assertEqual(_handler_calls(self.fixture), calls_before_reuse)
        events = _memory_events(self.fixture)
        self.assertEqual(len(events), 1)
        self.assertEqual(
            events[0].event_type,
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        )

    def test_forged_materialization_nonce_never_reaches_the_semantic_handler(self) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_recall(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_recall(self.fixture, materialized)
        _grant_embedding(self.fixture)
        forged_nonce = str(uuid4())

        try:
            forged = replace(materialized, operation_nonce=forged_nonce)
        except pin_values._MemoryActiveGenerationPinUnavailable:
            return

        result = _invoke_recall(
            self.fixture,
            forged,
            operation_id=forged_nonce,
        )

        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.response)
        self.assertEqual(_handler_calls(self.fixture), ())
        self.assertEqual(_model_calls(self.fixture), ())
        assert materialized._active_pin is not None
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()

    def test_empty_observe_confirms_empty_embeds_and_atomically_establishes_revision(
        self,
    ) -> None:
        materialized = self._materialize_observe(pin_fixtures.EMPTY_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "empty_observe_establish")

        result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), memory_contracts.MemoryObserveResponse)
        assert result.response is not None
        self.assertEqual(result.response.disposition, "retained")
        self.assertEqual(len(_model_calls(self.fixture)), 1)
        call = _only_handler_call(self.fixture)
        self.assertEqual(call["operation"], "observe")
        self.assertEqual(call["generation_state"], "empty")
        self.assertEqual(
            call["desired_embedding_settings_revision"],
            self.fixture.base.settings_revision,
        )
        self.assertEqual(
            call["phases"],
            ["confirmed_empty", "embedded", "established"],
        )
        self.assertEqual(
            _generation_row(self.fixture, pin_fixtures.EMPTY_SCOPE_ID),
            (
                _FIRST_GENERATION_PIN,
                pin_fixtures.EMBEDDING_PROVIDER_ID,
                pin_fixtures.EMBEDDING_MODEL_ID,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                self.fixture.base.embedding_binding.vector_space_digest,
            ),
        )

        retained = _retained_generation(self.fixture)
        with self.assertRaises(_MemoryObserveContextUnavailable):
            _ = retained.desired_embedding_settings_revision
        reused = _invoke_observe(self.fixture, materialized)
        self.assertEqual(reused.invocation_state, "unavailable")
        self.assertEqual(len(_handler_calls(self.fixture)), 1)
        self.assertEqual(len(_model_calls(self.fixture)), 1)

    def test_empty_observe_decline_confirms_empty_in_one_write_without_model_activity(
        self,
    ) -> None:
        materialized = self._materialize_observe(pin_fixtures.EMPTY_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _set_mode(self.fixture, "empty_observe_decline")

        with (
            patch.object(
                observe_invocations_observe_context_1,
                "_invoke_presealed_model_inference",
                side_effect=AssertionError("declined Observe must not infer"),
            ) as invoke_inference,
            patch.object(
                observe_invocations_observe_context_1,
                "_invoke_presealed_model_embedding",
                side_effect=AssertionError("declined Observe must not embed"),
            ) as invoke_embedding,
        ):
            result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), memory_contracts.MemoryObserveResponse)
        assert result.response is not None
        self.assertEqual(result.response.disposition, "declined")
        invoke_inference.assert_not_called()
        invoke_embedding.assert_not_called()
        self.assertEqual(_model_calls(self.fixture), ())
        self.assertIsNone(_generation_row(self.fixture, pin_fixtures.EMPTY_SCOPE_ID))
        call = _only_handler_call(self.fixture)
        self.assertEqual(call["generation_state"], "empty")
        self.assertEqual(
            call["desired_embedding_settings_revision"],
            self.fixture.base.settings_revision,
        )
        self.assertEqual(call["phases"], ["confirmed_empty_decline_write"])
        self.assertEqual(call["decline_write_row_count"], 0)

    def test_retention_inference_invalidates_active_confirmation_before_embedding(
        self,
    ) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_observe(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "active_observe_stale_after_retention")
        inference_inputs: list[tuple[str, ...]] = []
        successful_inference = bound_invocations._bound_result(
            "succeeded",
            response=ModelInferenceResponse.from_payload(
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "retain"}],
                }
            ),
        )

        def invoke_retention(**kwargs: Any):
            inference_inputs.append(tuple(kwargs["text_inputs"]))
            self.assertIsNone(kwargs["pre_provider_revalidation"]())
            return successful_inference

        with (
            patch.object(
                observe_invocations_observe_execution_2,
                "_retention_inference_child",
                return_value=object(),
            ),
            patch.object(
                observe_invocations_observe_context_1,
                "_invoke_presealed_model_inference",
                side_effect=invoke_retention,
            ) as invoke_inference,
            patch.object(
                observe_invocations_observe_context_1,
                "_invoke_presealed_model_embedding",
                side_effect=AssertionError("stale confirmation must block embedding egress"),
            ) as invoke_embedding,
        ):
            result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response)
        self.assertEqual(inference_inputs, [(_PROMPT_SENTINEL,)])
        self.assertEqual(invoke_inference.call_count, 1)
        invoke_embedding.assert_not_called()
        self.assertEqual(_model_calls(self.fixture), ())
        self.assertEqual(
            _only_handler_call(self.fixture)["phases"],
            [
                "confirmed_before_retention",
                "retention_inferred",
                "stale_embedding_caught",
            ],
        )
        self.assertEqual(
            _generation_row(self.fixture, pin_fixtures.ACTIVE_SCOPE_ID),
            (
                pin_fixtures.GENERATION_PIN,
                pin_fixtures.EMBEDDING_PROVIDER_ID,
                pin_fixtures.EMBEDDING_MODEL_ID,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                self.fixture.base.embedding_binding.vector_space_digest,
            ),
        )

    def test_empty_observe_settings_revision_drift_blocks_disclosure_and_embedding(
        self,
    ) -> None:
        materialized = self._materialize_observe(pin_fixtures.EMPTY_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _grant_embedding(self.fixture)
        replacement = replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.fixture.app_home),
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
            settings={
                "embedding_target": {
                    "provider_id": pin_fixtures.EMBEDDING_PROVIDER_ID,
                    "model_id": pin_fixtures.EMBEDDING_MODEL_ID,
                }
            },
            expected_revision=self.fixture.base.settings_revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=self.fixture.base.runtime,
        )
        self.assertNotEqual(replacement.revision, self.fixture.base.settings_revision)

        result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.response)
        self.assertEqual(_handler_calls(self.fixture), ())
        self.assertEqual(_model_calls(self.fixture), ())
        self.assertIsNone(_generation_row(self.fixture, pin_fixtures.EMPTY_SCOPE_ID))
        self.assertNotIn(
            _PROMPT_SENTINEL.encode(),
            database_path(self.fixture.app_home).read_bytes(),
        )

    def test_active_observe_rechecks_before_embedding_and_in_the_committed_write(
        self,
    ) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_observe(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "active_observe_success")

        result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), memory_contracts.MemoryObserveResponse)
        self.assertEqual(len(_model_calls(self.fixture)), 1)
        self.assertEqual(
            _only_handler_call(self.fixture)["phases"],
            ["confirmed_before_embedding", "embedded", "confirmed_in_commit"],
        )
        self.assertEqual(
            _generation_row(self.fixture, pin_fixtures.ACTIVE_SCOPE_ID),
            (
                pin_fixtures.GENERATION_PIN,
                pin_fixtures.EMBEDDING_PROVIDER_ID,
                pin_fixtures.EMBEDDING_MODEL_ID,
                MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                self.fixture.base.embedding_binding.vector_space_digest,
            ),
        )

    def test_active_observe_mismatch_after_committed_write_is_outcome_unknown(self) -> None:
        pin_fixtures._insert_active_generation(self.fixture.base)
        materialized = self._materialize_observe(pin_fixtures.ACTIVE_SCOPE_ID)
        _grant_observe(self.fixture, materialized)
        _grant_embedding(self.fixture)
        _set_mode(self.fixture, "active_observe_mismatch_after_commit")

        result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response)
        self.assertEqual(len(_model_calls(self.fixture)), 1)
        self.assertEqual(
            _only_handler_call(self.fixture)["phases"],
            [
                "confirmed_committed_write",
                "embedded",
                "post_write_mismatch_caught",
            ],
        )
        assert materialized._active_pin is not None
        with self.assertRaises(pin_values._MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()

    def _materialize_recall(self, scope_id: str):
        selection = replace(
            pin_fixtures._recall_selection(scope_id),
            policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        )
        return _materialize_memory_recall_participant(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.base.mounted_runtime,
            caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )

    def _materialize_observe(self, scope_id: str):
        selection = replace(
            pin_fixtures._observe_selection(scope_id),
            policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        )
        return _materialize_memory_observe_participant(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.base.mounted_runtime,
            caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )

    def _clear_retained_generation(self) -> None:
        for key in (
            self.fixture.retained_database_key,
            self.fixture.retained_generation_key,
        ):
            if hasattr(builtins, key):
                delattr(builtins, key)


def _invoke_recall(
    fixture: _Fixture,
    materialized: Any,
    *,
    operation_id: str | None = None,
):
    return recall_invocations_recall_execution_2._invoke_memory_recall_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.base.mounted_runtime,
        participant=materialized,
        text_inputs=(_PROMPT_SENTINEL,),
        operation_id=(materialized.operation_nonce if operation_id is None else operation_id),
        parent_operation_id=str(uuid4()),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


def _invoke_observe(fixture: _Fixture, materialized: Any):
    envelope = _seal_memory_observe_envelope(
        text_inputs=(_PROMPT_SENTINEL,),
        causal_exclusion_id=str(uuid4()),
    )
    return observe_invocations_observe_execution_2._invoke_memory_observe_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.base.mounted_runtime,
        participant=materialized,
        envelope=envelope,
        operation_id=materialized.operation_nonce,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=lambda: None,
    )


def _generation_row(fixture: _Fixture, scope_id: str):
    connection = connect_plugin_database(
        plugin_database_path(
            fixture.app_home,
            plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        )
    )
    try:
        row = connection.execute(
            """
            SELECT generation_pin,
                   embedding_provider_id,
                   embedding_model_id,
                   vector_space_schema_id,
                   vector_space_digest
            FROM active_generations
            WHERE memory_scope_id = ?
            """.strip(),
            (scope_id,),
        ).fetchone()
        return None if row is None else tuple(row)
    finally:
        connection.close()


def _retained_generation(fixture: _Fixture) -> Any:
    return getattr(builtins, fixture.retained_generation_key)


def _retained_database(fixture: _Fixture) -> Any:
    return getattr(builtins, fixture.retained_database_key)


def _active_generation_arguments(fixture: _Fixture) -> dict[str, str]:
    return {
        "generation_pin": pin_fixtures.GENERATION_PIN,
        "embedding_provider_id": pin_fixtures.EMBEDDING_PROVIDER_ID,
        "embedding_model_id": pin_fixtures.EMBEDDING_MODEL_ID,
        "vector_space_schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
        "vector_space_digest": fixture.base.embedding_binding.vector_space_digest,
    }


if __name__ == "__main__":
    unittest.main()
