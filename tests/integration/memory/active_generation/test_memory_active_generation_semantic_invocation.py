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
import branespace.app.services.memory.operation_invocations.observe_execution as observe_invocations_observe_execution_2
import branespace.app.services.memory.operation_invocations.recall_context as recall_invocations_recall_context_1
import branespace.app.services.memory.operation_invocations.recall_execution as recall_invocations_recall_execution_2
import branespace.app.services.memory.operation_invocations.recall_outcomes as recall_invocations_recall_outcomes_3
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
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory import memory_operations as memory_contracts
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from tests.support.memory.providers import plugin as pin_fixtures
from tests.support.memory.providers.active_generation import (
    _PROMPT_SENTINEL,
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

_COMPETING_GENERATION_PIN = "fixture-private-competing-generation-3e8c"


class MemoryActiveGenerationSemanticInvocationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.base.mounted_runtime.stop()))
        self.addCleanup(self._clear_retained_generation)
        self.addCleanup(
            lambda: self.assertFalse((self.fixture.app_home / "data" / "plugins").exists())
        )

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
