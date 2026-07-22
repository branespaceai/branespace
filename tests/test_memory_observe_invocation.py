from __future__ import annotations

import builtins
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory_operations import observations, observe_invocations
from branespace.app.services.memory_operations.authority_commands import (
    grant_memory_observe_authority,
    revoke_memory_observe_authority,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory_operations.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory_operations.observe_invocations import (
    _MemoryObserveContextUnavailable,
    _run_memory_observe_participant,
)
from branespace.app.services.memory_operations.plans import (
    MemoryObserveParticipantSelection,
    PreparedMemoryObserveParticipant,
    prepare_memory_observe_participant,
)
from branespace.app.services.model_embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.model_embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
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
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryObserveResponse,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_MODEL_ID as EMBEDDING_MODEL_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_ID as EMBEDDING_PROVIDER_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_PLUGIN_ID as EMBEDDING_PROVIDER_PLUGIN_ID,
)
from tests.model_embedding_provider_fixture import (
    _copy_contract_steward as _copy_models_contract_steward,
)
from tests.model_embedding_provider_fixture import (
    _write_provider_plugin as _write_embedding_provider,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_memory_operation_plan_dependencies import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _retention_dependency,
)
from tests.test_memory_operation_plans import (
    CALLER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
)
from tests.test_memory_operation_plans import (
    _Fixture as PlanFixture,
)
from tests.test_model_inference_invocation import grant_scoped_model_infer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MEMORY_MANIFEST = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"

MEMORY_PROVIDER_ID = "ai.branespace.fixture.memory_plan_1.observe"
_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"

_PROMPT_SENTINEL = "private observe prompt sentinel 77d2"
_RETENTION_SYSTEM_SENTINEL = "private retention policy sentinel 77d2"
_RETENTION_CANDIDATE_SENTINEL = "private retention candidate sentinel 77d2"
_DOCUMENT_SENTINEL = "private document chunk sentinel 77d2"
_PROVIDER_ERROR_SENTINEL = "private observe provider failure 77d2"


@dataclass(frozen=True, slots=True)
class _Fixture:
    app_home: Path
    source_root: Path
    mounted_runtime: MountedPluginRuntime
    participant: PreparedMemoryObserveParticipant
    mode_path: Path
    memory_call_log_path: Path
    inference_call_log_path: Path
    embedding_call_log_path: Path
    retained_callbacks_key: str


class MemoryObserveInvocationTests(unittest.TestCase):
    def test_persistence_denied_records_only_omission_before_any_active_surface(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                persistence_admitted=False,
                grant_authorities=False,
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
                    observe_invocations,
                    "_prepare_memory_observe_database_facet",
                    wraps=observe_invocations._prepare_memory_observe_database_facet,
                ) as prepare_database,
                patch.object(
                    observe_invocations,
                    "_record_memory_operation_intent",
                    wraps=observe_invocations._record_memory_operation_intent,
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "succeeded")
                self.assertIs(type(result.response), MemoryObserveResponse)
                assert result.response is not None
                self.assertEqual(result.response.disposition, expected_disposition)
                self.assertEqual(_private_rows(fixture), ((expected_disposition,),))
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "response_invalid")
                self.assertIsNone(result.response)
                self.assertEqual(_private_rows(fixture), ())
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, expected_state)
                self.assertIsNone(result.response)
                self.assertNotIn(_PROVIDER_ERROR_SENTINEL, result.invocation_reason)
                self.assertNotIn(_PROVIDER_ERROR_SENTINEL, repr(result))
                self.assertEqual(_private_rows(fixture), expected_rows)
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_reason"], expected_reason)
                self.assertIsNone(outcome.payload["observe_disposition"])

    def test_malformed_response_after_confirmed_write_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="malformed_after_commit")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(_private_rows(fixture), (("retained",),))
            outcome = _memory_outcome(fixture)
            self.assertEqual(outcome.payload["outcome_state"], "outcome_unknown")
            self.assertEqual(
                outcome.payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(outcome.payload["observe_disposition"])

    def test_database_freeze_failure_after_handler_entry_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with patch.object(
                observe_invocations._MemoryOperationDatabaseFacetOperation,
                "freeze_and_revoke",
                side_effect=RuntimeError("private freeze failure"),
            ):
                result = _invoke(fixture, mode="declined_commit")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertNotIn("private freeze failure", repr(result))
            self.assertEqual(_private_rows(fixture), (("declined",),))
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                with patch.object(
                    observe_invocations._MemoryOperationDatabaseFacetOperation,
                    "freeze_and_revoke",
                    return_value=object(),
                ):
                    result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response)
                self.assertEqual(_private_rows(fixture), ((disposition,),))
                outcome = _memory_outcome(fixture)
                self.assertEqual(outcome.payload["outcome_state"], "outcome_unknown")
                self.assertEqual(
                    outcome.payload["outcome_reason"],
                    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
                )
                self.assertIsNone(outcome.payload["observe_disposition"])

    def test_terminal_fact_failure_preserves_known_or_possible_private_effects(
        self,
    ) -> None:
        for mode, expected_rows in (
            ("declined_commit", (("declined",),)),
            ("failure_after_commit", (("retained",),)),
        ):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))

                with patch.object(
                    observe_invocations,
                    "_record_memory_operation_outcome",
                    side_effect=RuntimeError("terminal fact unavailable"),
                ):
                    result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response)
                self.assertEqual(_private_rows(fixture), expected_rows)
                self.assertEqual(
                    tuple(event.event_type for event in _memory_events(fixture)),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )

    def test_confirmed_write_then_caught_sticky_child_failure_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="commit_then_double_inference_caught")

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(len(_inference_calls(fixture)), 1)
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_private_rows(fixture), (("retained",),))
            self.assertEqual(
                _memory_outcome(fixture).payload["outcome_reason"],
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )

    def test_provider_base_exception_propagates_with_an_intent_only_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with self.assertRaises(BaseException) as raised:
                _invoke(fixture, mode="base_exception")

            self.assertEqual(type(raised.exception).__name__, "FixtureProviderInterrupt")
            self.assertIn("private observe provider interrupt 77d2", str(raised.exception))
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_private_rows(fixture), ())

    def test_retained_callbacks_are_revoked_after_successful_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
                self.assertEqual(_private_rows(fixture), (("retained",),))
            finally:
                if hasattr(builtins, fixture.retained_callbacks_key):
                    delattr(builtins, fixture.retained_callbacks_key)

    def test_noncanonical_causal_id_cannot_be_sealed_before_intent_or_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            outer_calls = 0

            def revoke_at_child_gate() -> None:
                nonlocal outer_calls
                outer_calls += 1
                if outer_calls == 3:
                    revoke_memory_observe_authority(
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
            self.assertEqual(_private_rows(fixture), ())

    def test_memory_contract_drift_during_pre_handler_checkpoint_blocks_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
            self.assertEqual(_private_rows(fixture), ())
            self.assertNotIn(
                _PROMPT_SENTINEL.encode(),
                database_path(fixture.app_home).read_bytes(),
            )

    def test_memory_contract_drift_at_retention_checkpoint_blocks_model_egress(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
            self.assertEqual(_private_rows(fixture), ())

    def test_custom_awaitable_response_never_runs_plugin_cleanup_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
                self.assertEqual(_private_rows(fixture), ())
            finally:
                for key in (fixture.retained_callbacks_key, awaitable_key):
                    if hasattr(builtins, key):
                        delattr(builtins, key)

    def test_plugin_owned_child_arguments_and_context_identities_are_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertIsNone(result.response)
                self.assertEqual(len(_inference_calls(fixture)), expected_inference_calls)
                self.assertEqual(len(_embedding_calls(fixture)), expected_embedding_calls)
                self.assertEqual(_private_rows(fixture), ())
                self.assertEqual(
                    _memory_outcome(fixture).payload["outcome_reason"],
                    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                )

    def test_cross_thread_callback_is_rejected_and_poisons_apparent_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, mode="cross_thread_inference_caught")

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertIsNone(result.response)
            self.assertEqual(len(_memory_provider_calls(fixture)), 1)
            self.assertEqual(_inference_calls(fixture), ())
            self.assertEqual(_embedding_calls(fixture), ())
            self.assertEqual(_inference_event_types(fixture), ())
            self.assertEqual(_embedding_event_types(fixture), ())
            self.assertEqual(_private_rows(fixture), ())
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
            ):
                fixture = _build_fixture(Path(tmpdir))

                result = _invoke(fixture, mode=mode)

                self.assertEqual(result.invocation_state, "provider_failed")
                self.assertIsNone(result.response)
                self.assertEqual(len(_inference_calls(fixture)), inference_call_count)
                self.assertEqual(_embedding_calls(fixture), ())
                self.assertEqual(_embedding_event_types(fixture), ())
                self.assertEqual(_private_rows(fixture), ())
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
            ):
                fixture = _build_fixture(Path(tmpdir))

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
                self.assertEqual(_private_rows(fixture), ())

    def test_all_host_facts_remain_content_free_while_private_storage_retains(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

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
            kernel_database = database_path(fixture.app_home).read_bytes()
            for sentinel in (
                _PROMPT_SENTINEL,
                _RETENTION_SYSTEM_SENTINEL,
                _RETENTION_CANDIDATE_SENTINEL,
                _DOCUMENT_SENTINEL,
            ):
                self.assertNotIn(sentinel.encode(), kernel_database)
                self.assertNotIn(sentinel, repr(result))
            self.assertEqual(_private_payloads(fixture), ((_PROMPT_SENTINEL,),))


def _build_fixture(
    root: Path,
    *,
    persistence_admitted: bool = True,
    grant_authorities: bool = True,
) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    mode_path = root / "memory-observe-mode.txt"
    memory_call_log_path = root / "memory-observe-calls.log"
    inference_call_log_path = root / "retention-inference-calls.log"
    embedding_call_log_path = root / "document-embedding-calls.log"
    retained_callbacks_key = f"_branespace_observe_callbacks_{uuid4().hex}"
    mode_path.write_text("retained_commit\n", encoding="utf-8")

    _write_memory_contract_steward(source_root)
    _copy_models_contract_steward(source_root)
    _write_caller(source_root)
    _write_memory_provider(
        source_root,
        mode_path=mode_path,
        call_log_path=memory_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    _write_model_inference_provider(
        source_root,
        call_log_path=inference_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    embedding_manifest = _write_embedding_provider(
        source_root,
        provider_call_log_path=embedding_call_log_path,
        behavior="valid",
    )
    (embedding_manifest.parent / "runtime.py").write_text(
        _embedding_runtime_source(embedding_call_log_path),
        encoding="utf-8",
    )

    for plugin_id in (
        EMBEDDING_PROVIDER_PLUGIN_ID,
        MODEL_PROVIDER_PLUGIN_ID,
        PROVIDER_ONE_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    if {
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    } & {activation.plugin_id for activation in runtime.activated_manifest_digests}:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime,
        source_roots=(source_root,),
    )
    owner = _activation(runtime.activated_manifest_digests, PROVIDER_ONE_PLUGIN_ID)
    embedding_binding = resolve_model_embedding_operation_binding(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=EMBEDDING_MODEL_ID,
    )
    plan_fixture = PlanFixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        call_logs=(memory_call_log_path, memory_call_log_path),
    )
    dependency = MemoryDependencyProfile.for_observe(
        "fixture.memory.dependencies.observe_execution.v1",
        owner,
        retention_inference=_retention_dependency(plan_fixture),
        document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
    )
    selection = MemoryObserveParticipantSelection(
        provider_id=MEMORY_PROVIDER_ID,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=MemoryScopeProfile("fixture.memory.scope.personal.v1"),
        recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
        downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
        policy=MemoryPolicyProfile(
            _PERSISTENCE_ADMITTED_POLICY_ID if persistence_admitted else _NO_PERSISTENCE_POLICY_ID
        ),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        dependency=dependency,
    )
    participant = prepare_memory_observe_participant(
        home=app_home,
        plugin_source_roots=(source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=selection,
    )
    fixture = _Fixture(
        app_home=app_home,
        source_root=source_root,
        mounted_runtime=mounted_runtime,
        participant=participant,
        mode_path=mode_path,
        memory_call_log_path=memory_call_log_path,
        inference_call_log_path=inference_call_log_path,
        embedding_call_log_path=embedding_call_log_path,
        retained_callbacks_key=retained_callbacks_key,
    )
    if grant_authorities:
        _grant_authorities(fixture)
    return fixture


def _grant_authorities(fixture: _Fixture) -> None:
    grant_memory_observe_authority(
        home=fixture.app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        selection=fixture.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )
    grant_scoped_model_infer(
        fixture.app_home,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=MODEL_INFER_PROVIDER_ID,
        provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        model_id=RETENTION_MODEL_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    grant_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=EMBEDDING_PROVIDER_ID,
        model_id=EMBEDDING_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
    )


def _invoke(
    fixture: _Fixture,
    *,
    mode: str,
    envelope: _SealedMemoryObserveEnvelope | None = None,
    operation_id: str | None = None,
    revalidate_outer_flow=lambda: None,
):
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")
    if envelope is None:
        envelope = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=str(uuid4()),
        )
    exact_operation_id = str(uuid4()) if operation_id is None else operation_id
    return _run_memory_observe_participant(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        participant=fixture.participant,
        materialized=None,
        envelope=envelope,
        operation_id=exact_operation_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        revalidate_outer_flow=revalidate_outer_flow,
    )


def _write_memory_contract_steward(source_root: Path) -> None:
    plugin_dir = source_root / "core.memory"
    plugin_dir.mkdir(parents=True)
    shutil.copy2(CORE_MEMORY_MANIFEST, plugin_dir / "plugin.json")
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["entrypoints"] != {} or manifest.get("runtime_artifacts", []) != []:
        raise AssertionError("contract steward fixture must remain source-only")


def _write_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_plan_caller"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MEMORY_OBSERVE_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "accepts": [_memory_contract_reference()],
                    }
                ],
            },
        ),
    )


def _write_memory_provider(
    source_root: Path,
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> None:
    plugin_dir = source_root / "memory_plan_provider_1"
    plugin_dir.mkdir(parents=True)
    migration_path = plugin_dir / "migrations" / "001_memory.sql"
    migration_path.parent.mkdir(parents=True)
    migration_path.write_text(
        """
CREATE TABLE observed_items (
    observation_id TEXT PRIMARY KEY NOT NULL,
    disposition TEXT NOT NULL,
    payload_text TEXT NOT NULL
);
""".strip()
        + "\n",
        encoding="utf-8",
    )
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=PROVIDER_ONE_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [_memory_contract_reference()],
                    }
                ],
                "requires": [
                    MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                    MODEL_EMBED_CAPABILITY_NAME,
                ],
                "contract_requirements": [
                    {
                        "name": MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                        "accepts": [_model_inference_contract_reference()],
                    },
                    {
                        "name": MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [_model_embedding_contract_reference()],
                    },
                ],
            },
            runtime_artifacts=["runtime.py"],
            migrations=["migrations/001_memory.sql"],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _memory_runtime_source(
            mode_path=mode_path,
            call_log_path=call_log_path,
            retained_callbacks_key=retained_callbacks_key,
        ),
        encoding="utf-8",
    )


def _memory_runtime_source(
    *,
    mode_path: Path,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> str:
    return f"""from __future__ import annotations

import builtins
import json
from threading import Thread

MODE_PATH = {str(mode_path)!r}
CALL_LOG_PATH = {str(call_log_path)!r}
RETAINED_CALLBACKS_KEY = {retained_callbacks_key!r}


class FixtureProviderInterrupt(BaseException):
    pass


class FixtureDatabaseInterrupt(BaseException):
    pass


class FixtureCustomAwaitable:
    def __init__(self):
        self.close_called = False
        self.aclose_called = False

    def __await__(self):
        if False:
            yield None
        return {{"schema_version": 1, "disposition": "declined"}}

    def close(self):
        self.close_called = True

    async def aclose(self):
        self.aclose_called = True


def append_log(value):
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, sort_keys=True) + "\\n")


def write_observation(context, request, disposition):
    payload_text = request.text_inputs[0] if disposition == "retained" else ""

    def work(database):
        database.execute(
            "INSERT INTO observed_items(observation_id, disposition, payload_text) "
            "VALUES (?, ?, ?)",
            (context.observation_id, disposition, payload_text),
        )

    context.provider_database.with_transaction(work)


def handle_observe(request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    append_log({{
        "mode": mode,
        "request_type": type(request).__name__,
        "request_object_id": id(request),
        "memory_scope_id": context.memory_scope_id,
        "causal_exclusion_id": context.causal_exclusion_id,
        "observation_id": context.observation_id,
        "operation_binding_digest": context.operation_binding_digest,
    }})

    if mode == "failure_before_commit":
        raise RuntimeError({_PROVIDER_ERROR_SENTINEL!r})
    if mode == "base_exception":
        raise FixtureProviderInterrupt("private observe provider interrupt 77d2")
    if mode == "failure_after_commit":
        write_observation(context, request, "retained")
        raise RuntimeError({_PROVIDER_ERROR_SENTINEL!r})
    if mode == "malformed_after_commit":
        write_observation(context, request, "retained")
        return {{"schema_version": 1, "disposition": "unsupported"}}
    if mode == "retained_without_commit":
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "declined_without_commit":
        return {{"schema_version": 1, "disposition": "declined"}}
    if mode == "declined_commit":
        write_observation(context, request, "declined")
        return {{"schema_version": 1, "disposition": "declined"}}
    if mode == "retain_callbacks_commit":
        write_observation(context, request, "retained")
        setattr(
            builtins,
            RETAINED_CALLBACKS_KEY,
            (
                context.infer_retention,
                context.embed_documents,
                context.provider_database.with_transaction,
            ),
        )
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "custom_awaitable":
        setattr(
            builtins,
            RETAINED_CALLBACKS_KEY,
            (
                context.infer_retention,
                context.embed_documents,
                context.provider_database.with_transaction,
            ),
        )
        escaped = FixtureCustomAwaitable()
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_awaitable", escaped)
        return escaped
    if mode == "cross_thread_inference_caught":
        outcomes = []

        def invoke_from_other_thread():
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except Exception:
                outcomes.append("denied")

        worker = Thread(target=invoke_from_other_thread)
        worker.start()
        worker.join()
        if outcomes != ["denied"]:
            raise RuntimeError("cross-thread callback was not denied")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "database_to_model_overlap_caught":
        def overlap_work(database):
            database.execute(
                "INSERT INTO observed_items(observation_id, disposition, payload_text) "
                "VALUES (?, ?, ?)",
                (context.observation_id, "retained", request.text_inputs[0]),
            )
            try:
                context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
            except Exception:
                pass

        try:
            context.provider_database.with_transaction(overlap_work)
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "model_to_database_overlap_caught":
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_model_context", context)
        try:
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except Exception:
                pass
        finally:
            delattr(builtins, RETAINED_CALLBACKS_KEY + "_model_context")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "database_base_exception_caught":
        def interrupted_work(database):
            database.execute(
                "INSERT INTO observed_items(observation_id, disposition, payload_text) "
                "VALUES (?, ?, ?)",
                (context.observation_id, "retained", request.text_inputs[0]),
            )
            raise FixtureDatabaseInterrupt("private database interrupt 77d2")

        try:
            context.provider_database.with_transaction(interrupted_work)
        except BaseException:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "model_base_exception_caught":
        setattr(builtins, RETAINED_CALLBACKS_KEY + "_model_interrupt", True)
        try:
            try:
                context.infer_retention(
                    text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
                )
            except BaseException:
                pass
        finally:
            delattr(builtins, RETAINED_CALLBACKS_KEY + "_model_interrupt")
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "inference_denial_caught":
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "double_inference_caught":
        context.infer_retention(
            text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
        )
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        try:
            write_observation(context, request, "retained")
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "double_embedding_caught":
        context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
        try:
            context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
        except Exception:
            pass
        try:
            write_observation(context, request, "retained")
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}
    if mode == "commit_then_double_inference_caught":
        write_observation(context, request, "retained")
        context.infer_retention(
            text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
        )
        try:
            context.infer_retention(
                text_inputs=({_RETENTION_CANDIDATE_SENTINEL!r},),
            )
        except Exception:
            pass
        return {{"schema_version": 1, "disposition": "retained"}}

    inference = context.infer_retention(
        text_inputs=(
            {_RETENTION_SYSTEM_SENTINEL!r},
            {_RETENTION_CANDIDATE_SENTINEL!r},
        ),
        max_output_tokens=19,
    )
    embedding = context.embed_documents(text_inputs=({_DOCUMENT_SENTINEL!r},))
    if inference.text_outputs != ("retain",) or len(embedding.float_vectors) != 1:
        raise RuntimeError("unexpected sealed child response")
    write_observation(context, request, "retained")
    return {{"schema_version": 1, "disposition": "retained"}}


def register(context):
    context.provide_capability(
        provider_id={MEMORY_PROVIDER_ID!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={MEMORY_PROVIDER_ID!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
"""


def _write_model_inference_provider(
    source_root: Path,
    *,
    call_log_path: Path,
    retained_callbacks_key: str,
) -> None:
    plugin_dir = source_root / "memory_dependency_models"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MODEL_INFER_CONTRACT_ID.removesuffix(".v1"),
                        "risk_class": "high",
                        "contract_references": [_model_inference_contract_reference()],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _model_inference_runtime_source(
            call_log_path,
            retained_callbacks_key=retained_callbacks_key,
        ),
        encoding="utf-8",
    )


def _model_inference_runtime_source(
    call_log_path: Path,
    *,
    retained_callbacks_key: str,
) -> str:
    return f"""from __future__ import annotations

import builtins
import json

CALL_LOG_PATH = {str(call_log_path)!r}
MODEL_CONTEXT_KEY = {retained_callbacks_key!r} + "_model_context"
MODEL_INTERRUPT_KEY = {retained_callbacks_key!r} + "_model_interrupt"


class FixtureModelInterrupt(BaseException):
    pass


def handle_model_infer(request):
    payload = request.payload
    call = {{
        "input": [dict(block) for block in payload["input"]],
        "requested_model_id": payload["model"]["requested_model_id"],
        "generation": dict(payload["generation"]),
    }}
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(call, sort_keys=True) + "\\n")
    if hasattr(builtins, MODEL_CONTEXT_KEY):
        memory_context = getattr(builtins, MODEL_CONTEXT_KEY)
        try:
            memory_context.provider_database.with_transaction(lambda _database: None)
        except Exception:
            pass
    if hasattr(builtins, MODEL_INTERRUPT_KEY):
        raise FixtureModelInterrupt("private model interrupt 77d2")
    return {{"schema_version": 1, "output": [{{"type": "text", "text": "retain"}}]}}


def register(context):
    context.provide_capability(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_provider_contract(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
    context.declare_model_inference_authority(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
"""


def _embedding_runtime_source(call_log_path: Path) -> str:
    from tests.test_memory_recall_embedding_invocation import _embedding_runtime_source

    return _embedding_runtime_source(call_log_path)


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, object],
    runtime_artifacts: list[str] | None = None,
    migrations: list[str] | None = None,
) -> dict[str, object]:
    manifest: dict[str, object] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [] if migrations is None else migrations,
        "settings_schema": {},
    }
    if runtime_artifacts is not None:
        manifest["runtime_artifacts"] = runtime_artifacts
    return manifest


def _memory_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
        "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
    }


def _model_inference_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }


def _model_embedding_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _activation(
    activations: tuple[ActivatedPluginManifestDigest, ...],
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in activations if item.plugin_id == plugin_id)


def _drifted_memory_runtime(fixture: _Fixture):
    runtime = fixture.mounted_runtime.loading_result
    original_sidecar = fixture.participant.provider_contract
    drifted_sidecar = replace(
        original_sidecar,
        contract_digest="sha256:" + ("7" * 64),
    )
    top_level_matches = tuple(
        sidecar for sidecar in runtime.provider_contract_sidecars if sidecar == original_sidecar
    )
    plugin_matches = tuple(
        sidecar
        for result in runtime.plugin_results
        if result.plugin_id == original_sidecar.provider_plugin_id
        for sidecar in result.provider_contract_sidecars
        if sidecar == original_sidecar
    )
    if len(top_level_matches) != 1 or len(plugin_matches) != 1:
        raise AssertionError("expected one exact Memory provider contract sidecar")
    return original_sidecar, replace(
        runtime,
        provider_contract_sidecars=tuple(
            drifted_sidecar if sidecar == original_sidecar else sidecar
            for sidecar in runtime.provider_contract_sidecars
        ),
        plugin_results=tuple(
            replace(
                result,
                provider_contract_sidecars=tuple(
                    drifted_sidecar if sidecar == original_sidecar else sidecar
                    for sidecar in result.provider_contract_sidecars
                ),
            )
            if result.plugin_id == original_sidecar.provider_plugin_id
            else result
            for result in runtime.plugin_results
        ),
    )


def _all_events(fixture: _Fixture):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def _memory_events(fixture: _Fixture):
    return tuple(
        event
        for event in _all_events(fixture)
        if event.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
        and event.source == MEMORY_OPERATION_EVENT_SOURCE
    )


def _memory_outcome(fixture: _Fixture):
    outcomes = tuple(
        event
        for event in _memory_events(fixture)
        if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
    )
    if len(outcomes) != 1:
        raise AssertionError(f"expected one Memory outcome fact, got {len(outcomes)}")
    return outcomes[0]


def _relevant_facts(fixture: _Fixture):
    relevant_types = {
        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        MODEL_INVOCATION_STARTED_EVENT_TYPE,
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(event for event in _all_events(fixture) if event.event_type in relevant_types)


def _inference_event_types(fixture: _Fixture) -> tuple[str, ...]:
    inference_types = {
        MODEL_INVOCATION_STARTED_EVENT_TYPE,
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(
        event.event_type for event in _all_events(fixture) if event.event_type in inference_types
    )


def _embedding_event_types(fixture: _Fixture) -> tuple[str, ...]:
    embedding_types = {
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    }
    return tuple(
        event.event_type for event in _all_events(fixture) if event.event_type in embedding_types
    )


def _memory_provider_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.memory_call_log_path)


def _inference_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.inference_call_log_path)


def _embedding_calls(fixture: _Fixture) -> tuple[dict[str, object], ...]:
    return _json_lines(fixture.embedding_call_log_path)


def _json_lines(path: Path) -> tuple[dict[str, object], ...]:
    if not path.exists():
        return ()
    return tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())


def _private_rows(fixture: _Fixture) -> tuple[tuple[str], ...]:
    database_file = plugin_database_path(
        fixture.app_home,
        plugin_id=PROVIDER_ONE_PLUGIN_ID,
    )
    if not database_file.exists():
        return ()
    with closing(connect_plugin_database(database_file)) as connection:
        rows = connection.execute(
            "SELECT disposition FROM observed_items ORDER BY observation_id"
        ).fetchall()
    return tuple((row[0],) for row in rows)


def _private_payloads(fixture: _Fixture) -> tuple[tuple[str], ...]:
    database_file = plugin_database_path(
        fixture.app_home,
        plugin_id=PROVIDER_ONE_PLUGIN_ID,
    )
    with closing(connect_plugin_database(database_file)) as connection:
        rows = connection.execute(
            "SELECT payload_text FROM observed_items ORDER BY observation_id"
        ).fetchall()
    return tuple((row[0],) for row in rows)


if __name__ == "__main__":
    unittest.main()
