from __future__ import annotations

import copy
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.embedding.invocation_events import (
    ModelEmbeddingInvocationEventContext,
    record_model_embedding_started_event,
    record_model_embedding_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    read_events_by_type,
)
from branespace.kernel.domain.models.model_embedding import (
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_EVENT_SOURCE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
    MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_RESPONSE_VALID_REASON,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS,
    MODEL_EMBEDDING_TERMINAL_PAYLOAD_FIELDS,
    ModelEmbeddingInvocationValidationError,
    model_embedding_started_payload,
    model_embedding_terminal_payload,
    parse_model_embedding_started_payload,
    parse_model_embedding_terminal_payload,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.support.models.embedding_invocations import EmbeddingFactFaultProvider
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_DOCUMENT_PREPROCESSING_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_NORMALIZATION,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    FIXTURE_QUERY_PREPROCESSING_ID,
    FIXTURE_REVISION_ID,
    FIXTURE_REVISION_KIND,
    build_model_embedding_fixture,
    model_embedding_request,
)
from tests.support.substrate.home import initialized_home

_VECTOR_SPACE_DIGEST = f"sha256:{'5' * 64}"
_AUTHORITY_SCOPE_DIGEST = ModelEmbeddingAuthorityScope.from_parts(
    provider_id="deterministic.embedding",
    provider_plugin_id="ai.branespace.test.embedding",
    provider_class="deterministic_test",
    model_id="deterministic.embedding.v1",
    vector_space_digest=_VECTOR_SPACE_DIGEST,
    data_egress_class="none",
    connection_type_id=None,
).digest
_DIGESTS = {
    "contract_digest": ("sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"),
    "activated_manifest_digest": f"sha256:{'2' * 64}",
    "runtime_artifact_revision": f"sha256:{'3' * 64}",
    "binding_digest": f"sha256:{'4' * 64}",
    "vector_space_digest": _VECTOR_SPACE_DIGEST,
    "authority_scope_digest": _AUTHORITY_SCOPE_DIGEST,
}
_CONTENT_SENTINEL = "embedding-content-sentinel-79c1"
_VECTOR_SENTINEL = "dmVjdG9yLXNlbnRpbmVsLTc5YzE="
_PROVIDER_SENTINEL = "provider-error-sentinel-79c1"


def embedding_request_payload(text: str):
    return model_embedding_request(text)


def embedding_response_payload():
    return {
        "schema_version": 1,
        "vectors": [{"data": "AACAPwAAgD8AAIA/AACAPw=="}],
        "vector_space": {
            "schema_id": "model.embed.vector_space.v1",
            "provider_id": FIXTURE_PROVIDER_ID,
            "provider_plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
            "provider_artifact_digest": f"sha256:{'a' * 64}",
            "model_id": FIXTURE_MODEL_ID,
            "revision_kind": FIXTURE_REVISION_KIND,
            "revision_id": FIXTURE_REVISION_ID,
            "dimensions": 4,
            "query_preprocessing_id": FIXTURE_QUERY_PREPROCESSING_ID,
            "document_preprocessing_id": FIXTURE_DOCUMENT_PREPROCESSING_ID,
            "encoding": "base64-f32le",
            "normalization": FIXTURE_NORMALIZATION,
            "distance_metric": "cosine",
        },
    }


def model_embedding_fixture(root: Path):
    return build_model_embedding_fixture(root)


def grant_model_embedding_authority(fixture):
    from branespace.app.services.models.embedding import grant_model_embedding_authority
    from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

    return grant_model_embedding_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def invoke_model_embedding_with_trace(fixture, *, text: str, storage_provider=None):
    from branespace.app.services.models.embedding import invoke_model_embedding_with_trace
    from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

    return invoke_model_embedding_with_trace(
        storage_provider=storage_provider,
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_embedding_request(text),
        provider_id=FIXTURE_PROVIDER_ID,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


class ModelEmbeddingInvocationPayloadTests(unittest.TestCase):
    def test_event_source_and_types_are_the_accepted_embedding_family(self) -> None:
        self.assertEqual(MODEL_EMBEDDING_EVENT_SOURCE, "kernel.model.embedding")
        self.assertEqual(
            (
                MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
            ),
            (
                "kernel.model.embedding.started",
                "kernel.model.embedding.completed",
                "kernel.model.embedding.failed",
                "kernel.model.embedding.response_invalid",
            ),
        )

    def test_started_payload_is_closed_metadata_only(self) -> None:
        payload = model_embedding_started_payload(**started_payload_arguments())

        self.assertEqual(frozenset(payload), MODEL_EMBEDDING_STARTED_PAYLOAD_FIELDS)
        self.assertEqual(payload, expected_started_payload())
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assert_payload_has_no_content(payload)
        self.assertEqual(parse_model_embedding_started_payload(payload), payload)

    def test_terminal_payloads_use_only_fixed_states_reasons_and_empty_summaries(
        self,
    ) -> None:
        cases = (
            (
                "completed",
                MODEL_EMBEDDING_RESPONSE_VALID_REASON,
                None,
                None,
                None,
            ),
            (
                "failed",
                MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
                MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
                MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
                None,
            ),
            (
                "failed",
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
                MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
                None,
            ),
            (
                "failed",
                MODEL_EMBEDDING_AUTHORITY_DENIED_REASON,
                None,
                None,
                None,
            ),
            (
                "failed",
                MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
                None,
                None,
                None,
            ),
            (
                "response_invalid",
                MODEL_EMBEDDING_RESPONSE_CONTRACT_INVALID_REASON,
                None,
                None,
                MODEL_EMBEDDING_RESPONSE_ERROR_TYPE,
            ),
        )
        for state, reason, error_type, error_reason, response_error in cases:
            with self.subTest(state=state, reason=reason):
                arguments = terminal_payload_arguments(
                    terminal_state=state,
                    terminal_reason=reason,
                    provider_error_type=error_type,
                    provider_error_reason=error_reason,
                    response_error=response_error,
                )

                payload = model_embedding_terminal_payload(**arguments)

                self.assertEqual(
                    frozenset(payload),
                    MODEL_EMBEDDING_TERMINAL_PAYLOAD_FIELDS,
                )
                self.assertEqual(payload["terminal_state"], state)
                self.assertEqual(payload["terminal_reason"], reason)
                self.assertEqual(payload["usage_summary"], {})
                self.assertEqual(payload["provider_trace_summary"], {})
                self.assertFalse(payload["payload_persisted"])
                self.assertFalse(payload["response_data_persisted"])
                self.assert_payload_has_no_content(payload)
                self.assertEqual(parse_model_embedding_terminal_payload(payload), payload)

    def test_payload_parsers_reject_content_fields_and_true_persistence_flags(self) -> None:
        started = dict(model_embedding_started_payload(**started_payload_arguments()))
        terminal = dict(
            model_embedding_terminal_payload(
                **terminal_payload_arguments(
                    terminal_state="completed",
                    terminal_reason=MODEL_EMBEDDING_RESPONSE_VALID_REASON,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )
            )
        )
        invalid_payloads = (
            (parse_model_embedding_started_payload, {**started, "text": _CONTENT_SENTINEL}),
            (parse_model_embedding_started_payload, {**started, "payload_persisted": True}),
            (
                parse_model_embedding_terminal_payload,
                {**terminal, "vectors": [_VECTOR_SENTINEL]},
            ),
            (
                parse_model_embedding_terminal_payload,
                {**terminal, "provider_body": _PROVIDER_SENTINEL},
            ),
            (
                parse_model_embedding_terminal_payload,
                {**terminal, "response_data_persisted": True},
            ),
        )

        for parser, payload in invalid_payloads:
            with (
                self.subTest(fields=tuple(payload)),
                self.assertRaises(ModelEmbeddingInvocationValidationError) as raised,
            ):
                parser(payload)
            rendered = str(raised.exception)
            self.assertNotIn(_CONTENT_SENTINEL, rendered)
            self.assertNotIn(_VECTOR_SENTINEL, rendered)
            self.assertNotIn(_PROVIDER_SENTINEL, rendered)

    def test_payload_rejects_impossible_or_mismatched_authority_identity(self) -> None:
        cases = (
            {"provider_class": "local_process"},
            {"data_egress_class": "local_machine"},
            {"authority_scope_digest": f"sha256:{'6' * 64}"},
        )
        for mutation in cases:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(ModelEmbeddingInvocationValidationError),
            ):
                model_embedding_started_payload(**(started_payload_arguments() | mutation))

    def test_terminal_payload_rejects_unfixed_pairs_and_nonempty_summaries(self) -> None:
        valid = terminal_payload_arguments(
            terminal_state="completed",
            terminal_reason=MODEL_EMBEDDING_RESPONSE_VALID_REASON,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
        invalid_overrides = (
            {"terminal_state": "succeeded"},
            {"terminal_reason": "raw_provider_response"},
            {
                "terminal_state": "completed",
                "terminal_reason": MODEL_EMBEDDING_PROVIDER_FAILED_REASON,
            },
            {"provider_error_type": "RawProviderError"},
            {"provider_error_reason": _PROVIDER_SENTINEL},
            {"response_error": _PROVIDER_SENTINEL},
            {"usage_summary": {"input_count": 1}},
            {"provider_trace_summary": {"provider_body": _PROVIDER_SENTINEL}},
        )

        for override in invalid_overrides:
            with (
                self.subTest(override=tuple(override)),
                self.assertRaises(ModelEmbeddingInvocationValidationError) as raised,
            ):
                model_embedding_terminal_payload(**{**valid, **override})
            self.assertNotIn(_PROVIDER_SENTINEL, str(raised.exception))

    def assert_payload_has_no_content(self, payload) -> None:
        rendered = str(payload)
        self.assertNotIn(_CONTENT_SENTINEL, rendered)
        self.assertNotIn(_VECTOR_SENTINEL, rendered)
        self.assertNotIn(_PROVIDER_SENTINEL, rendered)
        forbidden_fields = {
            "text",
            "input",
            "vectors",
            "vector",
            "data",
            "provider_body",
            "provider_headers",
            "secret",
            "score",
            "purpose",
            "input_count",
            "content_hash",
        }
        self.assertTrue(forbidden_fields.isdisjoint(payload))


class ModelEmbeddingInvocationEventRecorderTests(unittest.TestCase):
    def test_recorders_commit_and_confirm_metadata_only_facts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            context = event_context()
            runtime = load_plugin_runtime_providers(home=app_home, plugin_source_roots=())

            started = record_model_embedding_started_event(
                runtime_snapshot=runtime,
                app_home=app_home,
                context=context,
            )
            terminal = record_model_embedding_terminal_event(
                runtime_snapshot=runtime,
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_EMBEDDING_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            self.assertEqual(started.event_type, MODEL_EMBEDDING_STARTED_EVENT_TYPE)
            self.assertEqual(terminal.event_type, MODEL_EMBEDDING_COMPLETED_EVENT_TYPE)
            self.assertEqual(started.payload, expected_started_payload())
            self.assertEqual(
                terminal.payload,
                model_embedding_terminal_payload(
                    **terminal_payload_arguments(
                        terminal_state="completed",
                        terminal_reason=MODEL_EMBEDDING_RESPONSE_VALID_REASON,
                        provider_error_type=None,
                        provider_error_reason=None,
                        response_error=None,
                    )
                ),
            )

    def test_missing_post_commit_readback_is_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            provider = EmbeddingFactFaultProvider(
                select_core_storage(app_home).conversation_storage(), "missing"
            )
            runtime = load_plugin_runtime_providers(
                home=app_home, storage_provider=provider, plugin_source_roots=()
            )
            provider.enabled = True
            with self.assertRaises(TransactionOutcomeUnknownError):
                record_model_embedding_started_event(
                    app_home=app_home, context=event_context(), runtime_snapshot=runtime
                )
            events = read_events_by_type(
                database_path(app_home), event_types=(MODEL_EMBEDDING_STARTED_EVENT_TYPE,)
            )
            self.assertEqual(len(events), 1)


class ModelEmbeddingInvocationEventIntegrationTests(unittest.TestCase):
    def test_bound_child_optional_trace_does_not_wait_for_sqlite_contention(self) -> None:
        from branespace.app.services.models.embedding import bound_invocations
        from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_QUERY_PURPOSE
        from tests.integration.models.embedding.test_bound_model_embedding_invocations import (
            _child,
            _invoke,
        )
        from tests.support.models.embedding_invocations import (
            all_events,
            grant_embedding_authority,
        )

        for lock in ("IMMEDIATE", "EXCLUSIVE"):
            with self.subTest(lock=lock), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_model_embedding_fixture(Path(tmpdir))
                grant_embedding_authority(fixture)
                trace = bound_invocations.record_bound_embedding_trace
                attempts = []

                def contend(
                    prepared,
                    invocation_result,
                    *,
                    storage_session=None,
                    transaction_scope=None,
                    fixture=fixture,
                    lock=lock,
                    trace=trace,
                    attempts=attempts,
                ):
                    self.assertIsNone(storage_session)
                    self.assertIsNone(transaction_scope)
                    with closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as holder:
                        holder.execute(f"BEGIN {lock}")
                        started = perf_counter()
                        error = None
                        try:
                            trace(
                                prepared,
                                invocation_result,
                                storage_session=storage_session,
                                transaction_scope=transaction_scope,
                            )
                        except Exception as exc:
                            error = exc
                            raise
                        finally:
                            elapsed = perf_counter() - started
                            holder.rollback()
                            attempts.append((error, elapsed))

                with patch.object(bound_invocations, "record_bound_embedding_trace", contend):
                    result = _invoke(
                        fixture,
                        child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                        text_inputs=(_CONTENT_SENTINEL,),
                    )

                self.assertEqual(len(attempts), 1)
                error, elapsed = attempts[0]
                self.assertLess(elapsed, 0.5)
                self.assertIsNotNone(error)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertIsNotNone(result.response)
                self.assertEqual(fixture.provider_call_count, 1)
                self.assert_embedding_event_types(
                    fixture.app_home,
                    [MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_COMPLETED_EVENT_TYPE],
                )
                self.assertFalse(
                    any(
                        event.event_type == "kernel.capability.invocation.traced"
                        for event in all_events(fixture)
                    )
                )

    def test_committed_started_fact_with_lost_readback_suppresses_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)
            provider = EmbeddingFactFaultProvider(
                select_core_storage(fixture.app_home).conversation_storage(), "missing"
            )
            provider.enabled = True
            result = invoke_model_embedding_with_trace(
                fixture, text=_CONTENT_SENTINEL, storage_provider=provider
            )

            self.assertEqual(result.invocation_result.invocation_state, "outcome_unknown")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                MODEL_EMBEDDING_STARTED_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assert_embedding_event_types(
                fixture.app_home,
                [MODEL_EMBEDDING_STARTED_EVENT_TYPE],
            )
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_committed_terminal_fact_with_lost_readback_suppresses_vectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)
            provider = EmbeddingFactFaultProvider(
                select_core_storage(fixture.app_home).conversation_storage(),
                "missing",
                event_type=MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
            )
            provider.enabled = True
            result = invoke_model_embedding_with_trace(
                fixture, text=_CONTENT_SENTINEL, storage_provider=provider
            )

            self.assertEqual(result.invocation_result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assert_embedding_event_types(
                fixture.app_home,
                [
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                ],
            )
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_confirmed_started_fact_precedes_provider_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)
            from branespace.app.services.models.embedding import commands

            effects = []
            original_record = commands.record_model_embedding_started_event
            original_execute = commands._execute_model_embedding_provider

            def record_and_note(*args, **kwargs):
                event = original_record(*args, **kwargs)
                effects.append("started_confirmed")
                return event

            def execute_and_note(*args, **kwargs):
                effects.append("provider")
                return original_execute(*args, **kwargs)

            with (
                patch.object(
                    commands,
                    "record_model_embedding_started_event",
                    side_effect=record_and_note,
                ),
                patch.object(
                    commands,
                    "_execute_model_embedding_provider",
                    side_effect=execute_and_note,
                ),
            ):
                result = invoke_model_embedding_with_trace(
                    fixture,
                    text=_CONTENT_SENTINEL,
                )

            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(effects, ["started_confirmed", "provider"])
            self.assert_embedding_event_types(
                fixture.app_home,
                [
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                ],
            )

    def test_started_record_failure_has_zero_connection_secret_or_provider_effects(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)

            with patch(
                "branespace.app.services.models.embedding.commands."
                "record_model_embedding_started_event",
                side_effect=RuntimeError(_PROVIDER_SENTINEL),
            ):
                result = invoke_model_embedding_with_trace(
                    fixture,
                    text=_CONTENT_SENTINEL,
                )

            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                "model_embedding_invocation_record_failed",
            )
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assert_embedding_event_types(fixture.app_home, [])
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_provider_attempt_unknown_records_one_sanitized_failed_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)

            def provider_outcome_unknown(*, prepared):
                preparation = prepared.preparation
                return CapabilityProviderInvocationResult(
                    app_home=preparation.app_home,
                    command_name=preparation.command_name,
                    command_origin=preparation.command_origin,
                    command_allowed=True,
                    command_reason=preparation.command_reason,
                    caller_plugin_id=preparation.caller_plugin_id,
                    capability_name=preparation.capability_name,
                    requested_provider_id=preparation.requested_provider_id,
                    invocation_state="outcome_unknown",
                    invocation_reason=_PROVIDER_SENTINEL,
                    preparation=preparation,
                    request_envelope=prepared.request_envelope,
                    response_envelope=None,
                    provider_error_type=_PROVIDER_SENTINEL,
                    provider_error_reason=_PROVIDER_SENTINEL,
                    response_error=None,
                )

            with patch(
                "branespace.app.services.models.embedding.commands._execute_model_embedding_provider",
                side_effect=provider_outcome_unknown,
            ) as provider_attempt:
                result = invoke_model_embedding_with_trace(
                    fixture,
                    text=_CONTENT_SENTINEL,
                )

            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(provider_attempt.call_count, 1)
            self.assertEqual(fixture.provider_call_count, 0)
            events = self.read_embedding_events(fixture.app_home)
            self.assertEqual(
                [event.event_type for event in events],
                [MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_FAILED_EVENT_TYPE],
            )
            self.assertEqual(
                events[1].payload["terminal_reason"],
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertEqual(
                events[1].payload["provider_error_type"],
                MODEL_EMBEDDING_PROVIDER_ERROR_TYPE,
            )
            self.assertEqual(
                events[1].payload["provider_error_reason"],
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_terminal_commit_uncertainty_returns_no_vectors_and_does_not_retry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)

            with patch(
                "branespace.app.services.models.embedding.invocation_events."
                "record_model_embedding_terminal_event",
                side_effect=RuntimeError(_PROVIDER_SENTINEL),
            ):
                result = invoke_model_embedding_with_trace(
                    fixture,
                    text=_CONTENT_SENTINEL,
                )

            self.assertEqual(result.invocation_result.invocation_state, "outcome_unknown")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                "model_embedding_terminal_outcome_unknown",
            )
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assert_embedding_event_types(
                fixture.app_home,
                [MODEL_EMBEDDING_STARTED_EVENT_TYPE],
            )
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_terminal_readback_uncertainty_returns_no_vectors_and_does_not_retry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)

            with patch(
                "branespace.app.services.models.embedding.invocation_events."
                "record_model_embedding_terminal_event",
                side_effect=TimeoutError(_PROVIDER_SENTINEL),
            ):
                result = invoke_model_embedding_with_trace(
                    fixture,
                    text=_CONTENT_SENTINEL,
                )

            self.assertEqual(result.invocation_result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assert_sentinels_absent(fixture.app_home, result)

    def test_response_bearing_repr_suppresses_input_vectors_and_provider_details(self) -> None:
        request = ModelEmbeddingRequest.from_payload(embedding_request_payload(_CONTENT_SENTINEL))
        response_payload = embedding_response_payload()
        response_payload["vectors"][0]["data"] = _VECTOR_SENTINEL

        self.assertNotIn(_CONTENT_SENTINEL, repr(request))
        with self.assertRaises(ValueError):
            ModelEmbeddingResponse.from_payload(response_payload)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = model_embedding_fixture(Path(tmpdir))
            grant_model_embedding_authority(fixture)
            result = invoke_model_embedding_with_trace(
                fixture,
                text=_CONTENT_SENTINEL,
            )

        rendered = repr(result)
        self.assertNotIn(_CONTENT_SENTINEL, rendered)
        self.assertNotIn(_VECTOR_SENTINEL, rendered)
        self.assertNotIn(_PROVIDER_SENTINEL, rendered)
        for forbidden_attribute in ("preparation", "request_envelope", "_result"):
            with self.subTest(forbidden_attribute=forbidden_attribute):
                self.assertFalse(hasattr(result.invocation_result, forbidden_attribute))
        self.assertIsNotNone(result.invocation_result.response_envelope)

    def assert_embedding_event_types(self, app_home: Path, expected: list[str]) -> None:
        events = self.read_embedding_events(app_home)
        self.assertEqual([event.event_type for event in events], expected)

    def assert_sentinels_absent(self, app_home: Path, result) -> None:
        rendered = repr(result)
        for sentinel in (_CONTENT_SENTINEL, _VECTOR_SENTINEL, _PROVIDER_SENTINEL):
            self.assertNotIn(sentinel, rendered)
        for event in self.read_embedding_events(app_home):
            rendered_event = repr(event)
            for sentinel in (_CONTENT_SENTINEL, _VECTOR_SENTINEL, _PROVIDER_SENTINEL):
                self.assertNotIn(sentinel, rendered_event)

    def read_embedding_events(self, app_home: Path):
        return read_events_by_type(
            database_path(app_home),
            event_types=(
                MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
            ),
        )


def started_payload_arguments() -> dict[str, object]:
    return {
        "invocation_id": "123e4567-e89b-42d3-a456-426614174000",
        "command_name": "kernel.model_embedding.invoke",
        "command_origin": "local.cli",
        "caller_plugin_id": "ai.branespace.memory.default",
        "capability_name": "model.embed",
        "selected_provider_id": "deterministic.embedding",
        "selected_provider_plugin_id": "ai.branespace.test.embedding",
        "selected_model_id": "deterministic.embedding.v1",
        "request_schema_id": "model.embed.request.v1",
        "response_schema_id": "model.embed.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "contract_steward_plugin_id": "ai.branespace.core.models",
        "contract_id": "model.embed.v1",
        **_DIGESTS,
        "binding_schema_id": "model.embed.binding.v1",
        "vector_space_schema_id": "model.embed.vector_space.v1",
        "authority_scope_schema_id": "model.embed.authority_scope.v1",
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def terminal_payload_arguments(
    *,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> dict[str, object]:
    started = started_payload_arguments()
    started.pop("command_name")
    started.pop("command_origin")
    return {
        **started,
        "terminal_state": terminal_state,
        "terminal_reason": terminal_reason,
        "provider_error_type": provider_error_type,
        "provider_error_reason": provider_error_reason,
        "response_error": response_error,
        "usage_summary": {},
        "provider_trace_summary": {},
    }


def expected_started_payload() -> dict[str, object]:
    expected = copy.deepcopy(started_payload_arguments())
    return {"schema_version": 1, **expected}


def event_context() -> ModelEmbeddingInvocationEventContext:
    values = started_payload_arguments()
    for field_name in (
        "request_schema_id",
        "response_schema_id",
        "payload_persisted",
        "response_data_persisted",
    ):
        values.pop(field_name)
    return ModelEmbeddingInvocationEventContext(**values)
