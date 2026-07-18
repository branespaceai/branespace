from __future__ import annotations

import asyncio
import builtins
import json
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory_operations import (
    observe_invocations,
    recall_invocations,
)
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory_operations.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory_operations.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory_operations.observe_invocations import (
    _MemoryObserveContextUnavailable,
)
from branespace.app.services.memory_operations.recall_invocations import (
    _MemoryRecallContextUnavailable,
)
from branespace.app.services.model_embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.model_inference import bound_invocations
from branespace.app.services.plugin_settings import replace_plugin_settings
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.data_layer.sqlite.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory_operations import (
    MemoryObserveResponse,
    MemoryRecallResponse,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.model_inference import ModelInferenceResponse
from tests import test_memory_active_generation_pin_materialization as pin_fixtures

_PROMPT_SENTINEL = "private semantic generation prompt 3e8c"
_RECALLED_SENTINEL = "private semantic generation recall 3e8c"
_FIRST_GENERATION_PIN = "fixture-private-first-generation-3e8c"
_COMPETING_GENERATION_PIN = "fixture-private-competing-generation-3e8c"


@dataclass(frozen=True, slots=True)
class _Fixture:
    base: pin_fixtures._Fixture
    mode_path: Path
    retained_database_key: str
    retained_generation_key: str

    @property
    def app_home(self) -> Path:
        return self.base.app_home

    @property
    def source_root(self) -> Path:
        return self.base.source_root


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
                recall_invocations,
                "_host_authored_request",
                side_effect=AssertionError("empty Recall must not construct a semantic request"),
            ) as build_request,
            patch.object(
                recall_invocations,
                "_prepare_memory_recall_database_facet",
                side_effect=AssertionError("empty Recall must not open its ordinary database"),
            ) as prepare_database,
            patch.object(
                recall_invocations,
                "_invoke_presealed_model_embedding",
                side_effect=AssertionError("empty Recall must not embed"),
            ) as invoke_embedding,
        ):
            result = _invoke_recall(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), MemoryRecallResponse)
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
        self.assertIs(type(result.response), MemoryRecallResponse)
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
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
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
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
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
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            materialized._active_pin._reveal_for_same_provider_context()
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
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
        except _MemoryActiveGenerationPinUnavailable:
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
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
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
        self.assertIs(type(result.response), MemoryObserveResponse)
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
                pin_fixtures.FIXTURE_MODEL_ID,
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
                observe_invocations,
                "_invoke_presealed_model_inference",
                side_effect=AssertionError("declined Observe must not infer"),
            ) as invoke_inference,
            patch.object(
                observe_invocations,
                "_invoke_presealed_model_embedding",
                side_effect=AssertionError("declined Observe must not embed"),
            ) as invoke_embedding,
        ):
            result = _invoke_observe(self.fixture, materialized)

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(type(result.response), MemoryObserveResponse)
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
                observe_invocations,
                "_retention_inference_child",
                return_value=object(),
            ),
            patch.object(
                observe_invocations,
                "_invoke_presealed_model_inference",
                side_effect=invoke_retention,
            ) as invoke_inference,
            patch.object(
                observe_invocations,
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
                pin_fixtures.FIXTURE_MODEL_ID,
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
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
            settings={
                "embedding_target": {
                    "provider_id": pin_fixtures.EMBEDDING_PROVIDER_ID,
                    "model_id": pin_fixtures.FIXTURE_MODEL_ID,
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
        self.assertIs(type(result.response), MemoryObserveResponse)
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
                pin_fixtures.FIXTURE_MODEL_ID,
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
        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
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


def _build_fixture(root: Path) -> _Fixture:
    mode_path = root / "semantic-mode.txt"
    mode_path.write_text("must_not_run\n", encoding="utf-8")
    handler_log = root / "memory-handlers.log"
    retained_database_key = f"_branespace_semantic_database_{uuid4().hex}"
    retained_generation_key = f"_branespace_semantic_generation_{uuid4().hex}"
    runtime_source = _semantic_memory_runtime_source(
        mode_path=mode_path,
        handler_log=handler_log,
        retained_database_key=retained_database_key,
        retained_generation_key=retained_generation_key,
    )
    with patch.object(
        pin_fixtures,
        "_memory_runtime_source",
        return_value=runtime_source,
    ):
        base = pin_fixtures._build_fixture(root)
    return _Fixture(
        base=base,
        mode_path=mode_path,
        retained_database_key=retained_database_key,
        retained_generation_key=retained_generation_key,
    )


def _invoke_recall(
    fixture: _Fixture,
    materialized: Any,
    *,
    operation_id: str | None = None,
):
    return recall_invocations._invoke_memory_recall_participant(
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
    return observe_invocations._invoke_memory_observe_participant(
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


def _grant_recall(fixture: _Fixture, materialized: Any) -> None:
    grant_memory_recall_authority(
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
        selection=materialized.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _grant_observe(fixture: _Fixture, materialized: Any) -> None:
    grant_memory_observe_authority(
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
        selection=materialized.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _grant_embedding(fixture: _Fixture) -> None:
    grant_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        provider_id=pin_fixtures.EMBEDDING_PROVIDER_ID,
        model_id=pin_fixtures.FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
    )


def _set_mode(fixture: _Fixture, mode: str) -> None:
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")


def _handler_calls(fixture: _Fixture) -> tuple[dict[str, Any], ...]:
    path = fixture.base.memory_handler_log
    if not path.exists():
        return ()
    return tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)


def _only_handler_call(fixture: _Fixture) -> dict[str, Any]:
    calls = _handler_calls(fixture)
    if len(calls) != 1:
        raise AssertionError(f"expected one handler call, got {len(calls)}")
    return calls[0]


def _model_calls(fixture: _Fixture) -> tuple[str, ...]:
    path = fixture.base.model_handler_log
    if not path.exists():
        return ()
    return tuple(line for line in path.read_text(encoding="utf-8").splitlines() if line)


def _memory_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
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
        "embedding_model_id": pin_fixtures.FIXTURE_MODEL_ID,
        "vector_space_schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
        "vector_space_digest": fixture.base.embedding_binding.vector_space_digest,
    }


def _semantic_memory_runtime_source(
    *,
    mode_path: Path,
    handler_log: Path,
    retained_database_key: str,
    retained_generation_key: str,
) -> str:
    return f'''from __future__ import annotations

import builtins
import json

MODE_PATH = {str(mode_path)!r}
HANDLER_LOG = {str(handler_log)!r}
RETAINED_DATABASE_KEY = {retained_database_key!r}
RETAINED_GENERATION_KEY = {retained_generation_key!r}
RETAINED_CONTEXT = None
RETAINED_DATABASE = None


class FixtureSemanticInterrupt(BaseException):
    pass


def _append_log(payload):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, sort_keys=True) + "\\n")


def _row(database, memory_scope_id):
    return database.fetch_one(
        """
        SELECT generation_pin,
               embedding_provider_id,
               embedding_model_id,
               vector_space_schema_id,
               vector_space_digest
        FROM active_generations
        WHERE memory_scope_id = ?
        """.strip(),
        (memory_scope_id,),
    )


def _confirm_current(generation, row):
    generation.confirm_current(
        generation_pin=None if row is None else row[0],
        embedding_provider_id=None if row is None else row[1],
        embedding_model_id=None if row is None else row[2],
        vector_space_schema_id=None if row is None else row[3],
        vector_space_digest=None if row is None else row[4],
    )


def _confirm_established(generation, *, generation_pin, embedding, revision):
    vector_space = embedding.vector_space
    generation.confirm_established(
        generation_pin=generation_pin,
        embedding_provider_id=vector_space.payload["provider_id"],
        embedding_model_id=vector_space.payload["model_id"],
        vector_space_schema_id=vector_space.payload["schema_id"],
        vector_space_digest=vector_space.digest,
        desired_embedding_settings_revision=revision,
    )


def handle_recall(_request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    generation = context.embedding_generation
    phases = []
    call = {{
        "operation": "recall",
        "mode": mode,
        "generation_state": generation.state,
        "desired_embedding_settings_revision": (
            generation.desired_embedding_settings_revision
        ),
        "phases": phases,
    }}
    setattr(builtins, RETAINED_GENERATION_KEY, generation)
    setattr(builtins, RETAINED_DATABASE_KEY, context.provider_database)

    if mode == "active_recall_base_exception":
        phases.append("base_exception")
        _append_log(call)
        raise FixtureSemanticInterrupt("fixture semantic interrupt")

    if mode == "active_recall_mismatch_caught":
        def mismatch(database):
            row = _row(database, context.memory_scope_id)
            generation.confirm_current(
                generation_pin="wrong-generation-pin",
                embedding_provider_id=row[1],
                embedding_model_id=row[2],
                vector_space_schema_id=row[3],
                vector_space_digest=row[4],
            )

        try:
            context.provider_database.with_transaction(mismatch)
        except Exception:
            phases.append("mismatch_caught")
        _append_log(call)
        return {{"schema_version": 1, "items": []}}

    row = context.provider_database.with_transaction(
        lambda database: (
            _confirm_current(generation, _row(database, context.memory_scope_id)),
            _row(database, context.memory_scope_id),
        )[1]
    )
    phases.append("confirmed_before_embedding")
    context.embed_query()
    phases.append("embedded")
    row = context.provider_database.with_transaction(
        lambda database: (
            _confirm_current(generation, _row(database, context.memory_scope_id)),
            _row(database, context.memory_scope_id),
        )[1]
    )
    if row is None:
        raise RuntimeError("active generation disappeared")
    phases.append("confirmed_before_reveal")
    _append_log(call)
    return {{
        "schema_version": 1,
        "items": [{{"text": {_RECALLED_SENTINEL!r}}}],
    }}


def handle_observe(_request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    generation = context.embedding_generation
    revision = generation.desired_embedding_settings_revision
    phases = []
    call = {{
        "operation": "observe",
        "mode": mode,
        "generation_state": generation.state,
        "desired_embedding_settings_revision": revision,
        "phases": phases,
    }}
    setattr(builtins, RETAINED_GENERATION_KEY, generation)
    setattr(builtins, RETAINED_DATABASE_KEY, context.provider_database)

    if mode == "empty_observe_decline":
        def confirm_and_decline(database):
            _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
            return database.execute(
                "UPDATE active_generations SET generation_pin = generation_pin "
                "WHERE memory_scope_id = ?",
                (context.memory_scope_id,),
            )

        call["decline_write_row_count"] = (
            context.provider_database.with_transaction(confirm_and_decline)
        )
        phases.append("confirmed_empty_decline_write")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "declined"}}

    if mode == "empty_observe_establish":
        context.provider_database.with_transaction(
            lambda database: _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
        )
        phases.append("confirmed_empty")
        embedding = context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
        phases.append("embedded")

        def establish(database):
            _confirm_established(
                generation,
                generation_pin={_FIRST_GENERATION_PIN!r},
                embedding=embedding,
                revision=revision,
            )
            database.execute(
                "INSERT INTO active_generations ("
                "memory_scope_id, generation_pin, embedding_provider_id, "
                "embedding_model_id, vector_space_schema_id, vector_space_digest"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                (
                    context.memory_scope_id,
                    {_FIRST_GENERATION_PIN!r},
                    embedding.vector_space.payload["provider_id"],
                    embedding.vector_space.payload["model_id"],
                    embedding.vector_space.payload["schema_id"],
                    embedding.vector_space.digest,
                ),
            )

        context.provider_database.with_transaction(establish)
        phases.append("established")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    if mode == "active_observe_stale_after_retention":
        context.provider_database.with_transaction(
            lambda database: _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
        )
        phases.append("confirmed_before_retention")
        context.infer_retention(text_inputs=({_PROMPT_SENTINEL!r},))
        phases.append("retention_inferred")
        try:
            context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
        except Exception:
            phases.append("stale_embedding_caught")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    def confirm_and_touch(database):
        row = _row(database, context.memory_scope_id)
        _confirm_current(generation, row)
        database.execute(
            "UPDATE active_generations SET generation_pin = generation_pin "
            "WHERE memory_scope_id = ?",
            (context.memory_scope_id,),
        )

    context.provider_database.with_transaction(confirm_and_touch)
    phases.append(
        "confirmed_committed_write"
        if mode == "active_observe_mismatch_after_commit"
        else "confirmed_before_embedding"
    )
    context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
    phases.append("embedded")

    if mode == "active_observe_mismatch_after_commit":
        def mismatch(database):
            row = _row(database, context.memory_scope_id)
            generation.confirm_current(
                generation_pin="wrong-generation-pin",
                embedding_provider_id=row[1],
                embedding_model_id=row[2],
                vector_space_schema_id=row[3],
                vector_space_digest=row[4],
            )

        try:
            context.provider_database.with_transaction(mismatch)
        except Exception:
            phases.append("post_write_mismatch_caught")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    context.provider_database.with_transaction(confirm_and_touch)
    phases.append("confirmed_in_commit")
    _append_log(call)
    return {{"schema_version": 1, "disposition": "retained"}}


def _resolve_pin(query, context):
    global RETAINED_CONTEXT, RETAINED_DATABASE
    database = context.provider_database
    RETAINED_CONTEXT = context
    RETAINED_DATABASE = database
    row = _row(database, query.memory_scope_id)
    if query.memory_scope_id == {pin_fixtures.MALFORMED_SCOPE_ID!r}:
        return {{"schema_id": {pin_fixtures.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r}, "state": "empty"}}
    if query.memory_scope_id == {pin_fixtures.UNAVAILABLE_SCOPE_ID!r}:
        raise RuntimeError("private resolver failure")
    if row is None:
        return {{
            "schema_id": {pin_fixtures.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
            "state": "empty",
            "generation_pin": None,
            "embedding_provider_id": None,
            "embedding_model_id": None,
            "vector_space_schema_id": None,
            "vector_space_digest": None,
        }}
    return {{
        "schema_id": {pin_fixtures.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
        "state": "active",
        "generation_pin": row[0],
        "embedding_provider_id": row[1],
        "embedding_model_id": row[2],
        "vector_space_schema_id": row[3],
        "vector_space_digest": row[4],
    }}


def resolve_observe_pin(query, context):
    return _resolve_pin(query, context)


def resolve_recall_pin(query, context):
    return _resolve_pin(query, context)


def register(context):
    context.provide_capability(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        capability_name={pin_fixtures.MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        steward_plugin_id={pin_fixtures.MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={pin_fixtures.MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={pin_fixtures.MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        resolver=resolve_observe_pin,
    )
    context.provide_capability(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        capability_name={pin_fixtures.MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        steward_plugin_id={pin_fixtures.MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={pin_fixtures.MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={pin_fixtures.MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        resolver=resolve_recall_pin,
    )
'''


if __name__ == "__main__":
    unittest.main()
