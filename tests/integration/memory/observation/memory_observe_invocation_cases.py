from __future__ import annotations

import builtins
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as observe_invocations_database_facets_1
import branespace.app.services.memory.operation_invocations.observe_outcomes as observe_invocations_observe_outcomes_3
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveContextUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
)

from .memory_observe_invocation_facts import (
    _corpus_rows,
    _embedding_calls,
    _embedding_event_types,
    _inference_calls,
    _inference_event_types,
    _memory_events,
    _memory_outcome,
    _memory_provider_calls,
)
from .memory_observe_invocation_runtime import (
    _DOCUMENT_SENTINEL,
    _PROMPT_SENTINEL,
    _RETENTION_CANDIDATE_SENTINEL,
    _build_fixture,
    _drifted_memory_runtime,
    _invoke,
)


@contextmanager
def _fixture(**options):
    with tempfile.TemporaryDirectory() as root, _build_fixture(Path(root), **options) as fixture:
        yield fixture


class _MemoryObserveInvocationCases:
    def _assert_unknown_after_write(self, fixture, result, disposition: str) -> None:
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

    def test_malformed_response_after_confirmed_write_is_outcome_unknown(self) -> None:
        with _fixture() as fixture:
            result = _invoke(fixture, mode="malformed_after_commit")

            self._assert_unknown_after_write(fixture, result, "retained")

    def test_database_freeze_failure_after_handler_entry_is_outcome_unknown(self) -> None:
        with _fixture() as fixture:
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
            with self.subTest(mode=mode), _fixture() as fixture:
                with patch.object(
                    observe_invocations_database_facets_1._MemoryOperationDatabaseFacetOperation,
                    "freeze_and_revoke",
                    return_value=object(),
                ):
                    result = _invoke(fixture, mode=mode)

                self._assert_unknown_after_write(fixture, result, disposition)

    def test_terminal_fact_failure_preserves_known_or_possible_corpus_effects(
        self,
    ) -> None:
        for mode, expected_rows in (
            ("declined_commit", (("declined",),)),
            ("failure_after_commit", (("retained",),)),
        ):
            with self.subTest(mode=mode), _fixture() as fixture:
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
        with _fixture() as fixture:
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
        with _fixture() as fixture:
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

    def _assert_callbacks_revoked(self, infer_retention, embed_documents, with_transaction) -> None:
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

    def test_retained_callbacks_are_revoked_after_successful_return(self) -> None:
        with _fixture() as fixture:
            try:
                result = _invoke(fixture, mode="retain_callbacks_commit")
                infer_retention, embed_documents, with_transaction = getattr(
                    builtins,
                    fixture.retained_callbacks_key,
                )

                self._assert_callbacks_revoked(infer_retention, embed_documents, with_transaction)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(_inference_calls(fixture), ())
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_corpus_rows(fixture), (("retained",),))
            finally:
                if hasattr(builtins, fixture.retained_callbacks_key):
                    delattr(builtins, fixture.retained_callbacks_key)

    def test_memory_grant_revocation_at_child_gate_prevents_model_egress(self) -> None:
        with _fixture() as fixture:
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

    def _assert_contract_drift(self, fixture, *, mode: str, checkpoint: int) -> None:
        original_sidecar, drifted_runtime = _drifted_memory_runtime(fixture)
        checkpoint_count = 0

        def drift() -> None:
            nonlocal checkpoint_count
            checkpoint_count += 1
            if checkpoint_count == checkpoint:
                fixture.mounted_runtime._loading_result = drifted_runtime

        result = _invoke(
            fixture,
            mode=mode,
            revalidate_outer_flow=drift,
        )

        self.assertEqual(checkpoint_count, checkpoint)
        self.assertEqual(original_sidecar, fixture.participant.provider_contract)
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.response)

    def test_memory_contract_drift_during_pre_handler_checkpoint_blocks_handler(self) -> None:
        with _fixture() as fixture:
            self._assert_contract_drift(fixture, mode="declined_commit", checkpoint=2)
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
        with _fixture() as fixture:
            self._assert_contract_drift(fixture, mode="inference_denial_caught", checkpoint=3)
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(
                _inference_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_corpus_rows(fixture), ())

    def test_database_and_model_recursive_overlap_are_rejected_and_sticky(self) -> None:
        for mode, inference_call_count in (
            ("database_to_model_overlap_caught", 0),
            ("model_to_database_overlap_caught", 1),
        ):
            with self.subTest(mode=mode), _fixture() as fixture:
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
            with self.subTest(mode=mode), _fixture() as fixture:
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
