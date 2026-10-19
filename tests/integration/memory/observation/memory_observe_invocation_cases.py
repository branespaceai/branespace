from __future__ import annotations

import builtins
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_contracts.observations as observations
import branespace.app.services.memory.operation_databases.database_facets as observe_invocations_database_facets_1
import branespace.app.services.memory.operation_invocations.observe_execution as observe_invocations_observe_execution_2
import branespace.app.services.memory.operation_invocations.observe_outcomes as observe_invocations_observe_outcomes_3
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveContextUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryObserveResponse,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    RETENTION_MODEL_ID,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID as EMBEDDING_MODEL_ID,
)

from .memory_observe_invocation_facts import (
    _corpus_payloads,
    _corpus_rows,
    _embedding_calls,
    _embedding_event_types,
    _inference_calls,
    _inference_event_types,
    _memory_events,
    _memory_outcome,
    _memory_provider_calls,
    _relevant_facts,
)
from .memory_observe_invocation_runtime import (
    _DOCUMENT_SENTINEL,
    _PROMPT_SENTINEL,
    _PROVIDER_ERROR_SENTINEL,
    _RETENTION_CANDIDATE_SENTINEL,
    _RETENTION_SYSTEM_SENTINEL,
    _build_fixture,
    _drifted_memory_runtime,
    _invoke,
)


class _MemoryObserveInvocationCases:
    def test_persistence_denied_records_only_omission_before_any_active_surface(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(
                _build_fixture(
                    Path(tmpdir),
                    persistence_admitted=False,
                    grant_authorities=False,
                )
            )
            envelope = _seal_memory_observe_envelope(
                text_inputs=(_PROMPT_SENTINEL,),
                causal_exclusion_id=str(uuid4()),
            )
            outer_calls = 0

            def outer_revalidation() -> None:
                nonlocal outer_calls
                outer_calls += 1

            with (
                patch.object(
                    observe_invocations_observe_execution_2,
                    "_prepare_memory_observe_database_facet",
                    wraps=observe_invocations_observe_execution_2._prepare_memory_observe_database_facet,
                ) as prepare_database,
                patch.object(
                    observe_invocations_observe_execution_2,
                    "_record_memory_operation_intent",
                    wraps=observe_invocations_observe_execution_2._record_memory_operation_intent,
                ) as record_intent,
                patch.object(
                    observations.MemoryObserveRequest,
                    "from_payload",
                    wraps=observations.MemoryObserveRequest.from_payload,
                ) as validate_request,
            ):
                result = _invoke(
                    fixture,
                    mode="must_not_run",
                    envelope=envelope,
                    revalidate_outer_flow=outer_revalidation,
                )

            self.assertEqual(result.invocation_state, "persistence_denied")
            self.assertIsNone(result.response)
            prepare_database.assert_not_called()
            record_intent.assert_not_called()
            validate_request.assert_not_called()
            self.assertEqual(outer_calls, 0)
            self.assertEqual(_memory_provider_calls(fixture), ())
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_embedding_calls(fixture), ())
            events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,),
            )
            self.assertEqual(events[0].payload["outcome_state"], "omitted")
            self.assertEqual(
                events[0].payload["outcome_reason"],
                MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
            )

    def test_retained_and_declined_responses_each_require_and_confirm_a_write(
        self,
    ) -> None:
        for mode, expected_disposition, child_counts in (
            ("retained_commit", "retained", (1, 1)),
            ("declined_commit", "declined", (0, 0)),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertIs(type(result.response), MemoryObserveResponse)
                assert result.response is not None
                self.assertEqual(result.response.disposition, expected_disposition)
                self.assertEqual(_corpus_rows(fixture), ((expected_disposition,),))
                self.assertEqual(len(_inference_calls(fixture)), child_counts[0])
                self.assertEqual(len(_embedding_calls(fixture)), child_counts[1])
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_state"], "success")
                self.assertEqual(
                    outcome.payload["outcome_reason"],
                    MEMORY_OBSERVE_SUCCEEDED_REASON,
                )
                self.assertEqual(
                    outcome.payload["observe_disposition"],
                    expected_disposition,
                )

    def test_valid_retained_or_declined_response_without_a_write_is_rejected(self) -> None:
        for mode in ("retained_without_commit", "declined_without_commit"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "response_invalid")
                self.assertIsNone(result.response)
                self.assertEqual(_corpus_rows(fixture), ())
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_state"], "failed")
                self.assertEqual(
                    outcome.payload["outcome_reason"],
                    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
                )
                self.assertIsNone(outcome.payload["observe_disposition"])

    def test_handler_failure_before_commit_is_failed_but_after_commit_is_unknown(
        self,
    ) -> None:
        for mode, expected_state, expected_reason, expected_rows in (
            (
                "failure_before_commit",
                "provider_failed",
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                (),
            ),
            (
                "failure_after_commit",
                "outcome_unknown",
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
                (("retained",),),
            ),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, expected_state)
                self.assertIsNone(result.response)
                self.assertNotIn(_PROVIDER_ERROR_SENTINEL, result.invocation_reason)
                self.assertNotIn(_PROVIDER_ERROR_SENTINEL, repr(result))
                self.assertEqual(_corpus_rows(fixture), expected_rows)
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_reason"], expected_reason)
                self.assertIsNone(outcome.payload["observe_disposition"])

    def test_malformed_response_after_confirmed_write_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            result = _invoke(fixture, mode="malformed_after_commit")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(_corpus_rows(fixture), (("retained",),))
            outcome = _memory_outcome(fixture)
            self.assertEqual(outcome.payload["outcome_state"], "outcome_unknown")
            self.assertEqual(
                outcome.payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(outcome.payload["observe_disposition"])

    def test_database_freeze_failure_after_handler_entry_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            with patch.object(
                observe_invocations_database_facets_1._MemoryOperationDatabaseFacetOperation,
                "freeze_and_revoke",
                side_effect=RuntimeError("private freeze failure"),
            ):
                result = _invoke(fixture, mode="declined_commit")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertNotIn("private freeze failure", repr(result))
            self.assertEqual(_corpus_rows(fixture), (("declined",),))
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )

    def test_malformed_database_snapshot_after_confirmed_write_is_unknown(self) -> None:
        for mode, disposition in (
            ("retained_commit", "retained"),
            ("declined_commit", "declined"),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                with patch.object(
                    observe_invocations_database_facets_1._MemoryOperationDatabaseFacetOperation,
                    "freeze_and_revoke",
                    return_value=object(),
                ):
                    result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response)
                self.assertEqual(_corpus_rows(fixture), ((disposition,),))
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_state"], "outcome_unknown")
                self.assertEqual(
                    outcome.payload["outcome_reason"],
                    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
                )
                self.assertIsNone(outcome.payload["observe_disposition"])

    def test_terminal_fact_failure_preserves_known_or_possible_corpus_effects(
        self,
    ) -> None:
        for mode, expected_rows in (
            ("declined_commit", (("declined",),)),
            ("failure_after_commit", (("retained",),)),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                with patch.object(
                    observe_invocations_observe_outcomes_3,
                    "_record_memory_operation_outcome",
                    side_effect=RuntimeError("terminal fact unavailable"),
                ):
                    result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response)
                self.assertEqual(_corpus_rows(fixture), expected_rows)
                self.assertEqual(
                    tuple(event.event_type for event in _memory_events(fixture)),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )

    def test_confirmed_write_then_caught_sticky_child_failure_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            result = _invoke(fixture, mode="commit_then_double_inference_caught")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(len(_inference_calls(fixture)), 1)
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_corpus_rows(fixture), (("retained",),))
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )

    def test_provider_base_exception_propagates_with_an_intent_only_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            with self.assertRaises(BaseException) as raised:
                _invoke(fixture, mode="base_exception")

            self.assertEqual(type(raised.exception).__name__, "FixtureProviderInterrupt")
            self.assertIn("private observe provider interrupt 77d2", str(raised.exception))
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_corpus_rows(fixture), ())

    def test_retained_callbacks_are_revoked_after_successful_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            try:
                result = _invoke(fixture, mode="retain_callbacks_commit")
                infer_retention, embed_documents, with_transaction = getattr(
                    builtins,
                    fixture.retained_callbacks_key,
                )

                for callback in (
                    lambda: infer_retention(
                        text_inputs=(_RETENTION_CANDIDATE_SENTINEL,),
                    ),
                    lambda: embed_documents(text_inputs=(_DOCUMENT_SENTINEL,)),
                    lambda: with_transaction(lambda _database: None),
                ):
                    with (
                        self.subTest(callback=repr(callback)),
                        self.assertRaises(_MemoryObserveContextUnavailable),
                    ):
                        callback()

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(_inference_calls(fixture), ())
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_corpus_rows(fixture), (("retained",),))
            finally:
                if hasattr(builtins, fixture.retained_callbacks_key):
                    delattr(builtins, fixture.retained_callbacks_key)

    def test_noncanonical_causal_id_cannot_be_sealed_before_intent_or_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            with self.assertRaisesRegex(ValueError, "Memory Observe envelope unavailable"):
                _seal_memory_observe_envelope(
                    text_inputs=(_PROMPT_SENTINEL,),
                    causal_exclusion_id="AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
                )

            self.assertEqual(_memory_events(fixture), ())
            self.assertEqual(_memory_provider_calls(fixture), ())
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_embedding_calls(fixture), ())

    def test_memory_grant_revocation_at_child_gate_prevents_model_egress(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            outer_calls = 0

            def revoke_at_child_gate() -> None:
                nonlocal outer_calls
                outer_calls += 1
                if outer_calls == 3:
                    revoke_memory_observe_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        home=fixture.app_home,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        selection=fixture.participant.selection,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(fixture.source_root,),
                    )

            result = _invoke(
                fixture,
                mode="inference_denial_caught",
                revalidate_outer_flow=revoke_at_child_gate,
            )

            self.assertEqual(outer_calls, 3)
            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(
                _inference_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )
            self.assertEqual(_corpus_rows(fixture), ())

    def test_memory_contract_drift_during_pre_handler_checkpoint_blocks_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            original_sidecar, drifted_runtime = _drifted_memory_runtime(fixture)
            checkpoint_count = 0

            def drift_at_pre_handler_checkpoint() -> None:
                nonlocal checkpoint_count
                checkpoint_count += 1
                if checkpoint_count == 2:
                    fixture.mounted_runtime._loading_result = drifted_runtime

            result = _invoke(
                fixture,
                mode="declined_commit",
                revalidate_outer_flow=drift_at_pre_handler_checkpoint,
            )

            self.assertEqual(checkpoint_count, 2)
            self.assertEqual(original_sidecar, fixture.participant.provider_contract)
            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(_memory_provider_calls(fixture), ())
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_corpus_rows(fixture), ())
            self.assertNotIn(
                _PROMPT_SENTINEL.encode(),
                database_path(fixture.app_home).read_bytes(),
            )

    def test_memory_contract_drift_at_retention_checkpoint_blocks_model_egress(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            original_sidecar, drifted_runtime = _drifted_memory_runtime(fixture)
            checkpoint_count = 0

            def drift_at_retention_checkpoint() -> None:
                nonlocal checkpoint_count
                checkpoint_count += 1
                if checkpoint_count == 3:
                    fixture.mounted_runtime._loading_result = drifted_runtime

            result = _invoke(
                fixture,
                mode="inference_denial_caught",
                revalidate_outer_flow=drift_at_retention_checkpoint,
            )

            self.assertEqual(checkpoint_count, 3)
            self.assertEqual(original_sidecar, fixture.participant.provider_contract)
            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(
                _inference_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_corpus_rows(fixture), ())

    def test_custom_awaitable_response_never_runs_plugin_cleanup_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            awaitable_key = fixture.retained_callbacks_key + "_awaitable"
            try:
                result = _invoke(fixture, mode="custom_awaitable")
                escaped = getattr(builtins, awaitable_key)
                infer_retention, embed_documents, with_transaction = getattr(
                    builtins,
                    fixture.retained_callbacks_key,
                )

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertIsNone(result.response)
                self.assertFalse(escaped.close_called)
                self.assertFalse(escaped.aclose_called)
                for callback in (
                    lambda: infer_retention(
                        text_inputs=(_RETENTION_CANDIDATE_SENTINEL,),
                    ),
                    lambda: embed_documents(text_inputs=(_DOCUMENT_SENTINEL,)),
                    lambda: with_transaction(lambda _database: None),
                ):
                    with (
                        self.subTest(callback=repr(callback)),
                        self.assertRaises(_MemoryObserveContextUnavailable),
                    ):
                        callback()
                self.assertEqual(_inference_calls(fixture), ())
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_corpus_rows(fixture), ())
            finally:
                for key in (fixture.retained_callbacks_key, awaitable_key):
                    if hasattr(builtins, key):
                        delattr(builtins, key)

    def test_plugin_owned_child_arguments_and_context_identities_are_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))
            operation_id = str(uuid4())
            causal_exclusion_id = str(uuid4())
            envelope = _seal_memory_observe_envelope(
                text_inputs=(_PROMPT_SENTINEL,),
                causal_exclusion_id=causal_exclusion_id,
            )

            result = _invoke(
                fixture,
                mode="retained_commit",
                envelope=envelope,
                operation_id=operation_id,
            )

            self.assertEqual(result.invocation_state, "succeeded")
            inference_calls = _inference_calls(fixture)
            self.assertEqual(len(inference_calls), 1)
            self.assertEqual(
                inference_calls[0],
                {
                    "generation": {"max_output_tokens": 19},
                    "input": [
                        {"text": _RETENTION_SYSTEM_SENTINEL, "type": "text"},
                        {"text": _RETENTION_CANDIDATE_SENTINEL, "type": "text"},
                    ],
                    "requested_model_id": RETENTION_MODEL_ID,
                },
            )
            self.assertEqual(
                _embedding_calls(fixture),
                (
                    {
                        "input": [{"text": _DOCUMENT_SENTINEL, "type": "text"}],
                        "purpose": "retrieval_document",
                        "requested_model_id": EMBEDDING_MODEL_ID,
                    },
                ),
            )
            provider_call = _memory_provider_calls(fixture)[0]
            self.assertEqual(provider_call["request_type"], "MemoryObserveRequest")
            self.assertEqual(provider_call["request_object_id"], id(envelope.request))
            self.assertEqual(provider_call["memory_scope_id"], "fixture.memory.scope.personal.v1")
            self.assertEqual(provider_call["causal_exclusion_id"], causal_exclusion_id)
            self.assertEqual(provider_call["observation_id"], envelope.observation_id)
            self.assertEqual(
                provider_call["operation_binding_digest"],
                fixture.participant.binding.digest,
            )
            self.assertNotEqual(envelope.observation_id, operation_id)

    def test_each_child_is_at_most_once_and_a_caught_second_attempt_stays_sticky(
        self,
    ) -> None:
        for mode, expected_inference_calls, expected_embedding_calls in (
            ("double_inference_caught", 1, 0),
            ("double_embedding_caught", 0, 1),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertIsNone(result.response)
                self.assertEqual(len(_inference_calls(fixture)), expected_inference_calls)
                self.assertEqual(len(_embedding_calls(fixture)), expected_embedding_calls)
                self.assertEqual(_corpus_rows(fixture), ())
                self.assertEqual(
                    _memory_outcome(fixture).payload["outcome_reason"],
                    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                )

    def test_cross_thread_callback_is_rejected_and_poisons_apparent_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            result = _invoke(fixture, mode="cross_thread_inference_caught")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_inference_event_types(fixture), ())
            self.assertEqual(_embedding_event_types(fixture), ())
            self.assertEqual(_corpus_rows(fixture), ())
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            )

    def test_database_and_model_recursive_overlap_are_rejected_and_sticky(self) -> None:
        for mode, inference_call_count in (
            ("database_to_model_overlap_caught", 0),
            ("model_to_database_overlap_caught", 1),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertIsNone(result.response)
                self.assertEqual(len(_inference_calls(fixture)), inference_call_count)
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_embedding_event_types(fixture), ())
                self.assertEqual(_corpus_rows(fixture), ())
                self.assertEqual(
                    _memory_outcome(fixture).payload["outcome_reason"],
                    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                )
                self.assertEqual(
                    _inference_event_types(fixture),
                    (
                        (
                            MODEL_INVOCATION_STARTED_EVENT_TYPE,
                            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                        )
                        if inference_call_count
                        else ()
                    ),
                )

    def test_caught_database_or_model_base_exception_cannot_become_success(self) -> None:
        for mode, exception_type, child_event_types, inference_call_count in (
            ("database_base_exception_caught", "FixtureDatabaseInterrupt", (), 0),
            (
                "model_base_exception_caught",
                "FixtureModelInterrupt",
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
                1,
            ),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as fixture_lifetime,
            ):
                fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

                with self.assertRaises(BaseException) as raised:
                    _invoke(fixture, mode=mode)

                self.assertEqual(type(raised.exception).__name__, exception_type)
                self.assertEqual(
                    tuple(event.event_type for event in _memory_events(fixture)),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )
                self.assertEqual(_inference_event_types(fixture), child_event_types)
                self.assertEqual(len(_inference_calls(fixture)), inference_call_count)
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_embedding_event_types(fixture), ())
                self.assertEqual(_corpus_rows(fixture), ())

    def test_host_facts_remain_content_free_while_selected_corpus_retains(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as fixture_lifetime:
            fixture = fixture_lifetime.enter_context(_build_fixture(Path(tmpdir)))

            result = _invoke(fixture, mode="retained_commit")

            self.assertEqual(result.invocation_state, "succeeded")
            memory_events = _memory_events(fixture)
            self.assertEqual(
                tuple(event.event_type for event in memory_events),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                frozenset(memory_events[0].payload),
                MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                frozenset(memory_events[1].payload),
                MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
            )
            self.assertEqual(
                parse_memory_operation_intent_payload(memory_events[0].payload),
                memory_events[0].payload,
            )
            self.assertEqual(
                parse_memory_operation_outcome_payload(memory_events[1].payload),
                memory_events[1].payload,
            )
            for event in _relevant_facts(fixture):
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
                serialized = repr(dict(event.payload))
                for sentinel in (
                    _PROMPT_SENTINEL,
                    _RETENTION_SYSTEM_SENTINEL,
                    _RETENTION_CANDIDATE_SENTINEL,
                    _DOCUMENT_SENTINEL,
                ):
                    self.assertNotIn(sentinel, serialized)
            selected_database = database_path(fixture.app_home).read_bytes()
            self.assertNotIn(_PROMPT_SENTINEL, repr(result))
            for sentinel in (
                _RETENTION_SYSTEM_SENTINEL,
                _RETENTION_CANDIDATE_SENTINEL,
                _DOCUMENT_SENTINEL,
            ):
                self.assertNotIn(sentinel.encode(), selected_database)
                self.assertNotIn(sentinel, repr(result))
            self.assertEqual(_corpus_payloads(fixture), ((_PROMPT_SENTINEL,),))
