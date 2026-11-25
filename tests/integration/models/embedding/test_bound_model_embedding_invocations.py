from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.models.embedding import bound_invocations
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
    _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
    _BOUND_EMBEDDING_REQUEST_INVALID_REASON,
    _BOUND_EMBEDDING_RESPONSE_INVALID_REASON,
    _BOUND_EMBEDDING_SUCCEEDED_REASON,
    _BOUND_EMBEDDING_UNAVAILABLE_REASON,
    _BoundModelEmbeddingInvocationResult,
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
    INTERNAL_RELEVANCE_QUERY_COMMAND_ORIGIN,
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    ModelEmbeddingRequest,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.support.models import embedding_provider as fixture_module
from tests.support.models.embedding_invocations import (
    all_events,
    embedding_event_types,
    forbidden_payload_key_present,
    grant_embedding_authority,
    revoke_embedding_authority,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    ModelEmbeddingProviderFixture,
    build_model_embedding_fixture,
)


class BoundModelEmbeddingInvocationTests(unittest.TestCase):
    def test_preflight_diagnostic_names_boundary_without_disclosing_exception_or_input(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            with (
                patch.object(
                    bound_invocations,
                    "resolve_model_embedding_operation_binding",
                    side_effect=RuntimeError("secret provider body /private/provider/path"),
                ),
                self.assertLogs(bound_invocations.__name__, level="WARNING") as captured,
            ):
                result = _invoke(fixture, child=child, text_inputs=("private message",))
            self.assertEqual(result.invocation_state, "unavailable")
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())
            self.assertEqual(len(captured.records), 1)
            self.assertEqual(
                captured.records[0].getMessage(),
                "bound_embedding_preflight_unavailable stage=binding_resolution",
            )
            self.assertIsNone(captured.records[0].exc_info)

    def test_published_child_loads_once_and_observes_caller_changeback_and_grants(self):
        write_caller = fixture_module._write_caller_plugin

        def executable_caller(root):
            path = write_caller(root)
            payload = json.loads(path.read_text())
            payload["entrypoints"] = {"python": "runtime:register"}
            payload["runtime_artifacts"] = ["runtime.py"]
            path.write_text(json.dumps(payload))
            (path.parent / "runtime.py").write_text("def register(context):\n    pass\n")
            return path

        for change in ("none", "revoke", "changeback"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                with patch.object(fixture_module, "_write_caller_plugin", executable_caller):
                    fixture = build_model_embedding_fixture(Path(directory))
                grant_embedding_authority(fixture)
                child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
                changed = False

                def checkpoint(change=change, fixture=fixture):
                    nonlocal changed
                    if changed:
                        return None
                    changed = True
                    if change == "revoke":
                        revoke_embedding_authority(fixture)
                    elif change == "changeback":
                        arguments = dict(
                            home=fixture.app_home,
                            plugin_source_roots=(fixture.plugin_source_root,),
                            plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        )
                        disable_plugin(**arguments)
                        enable_plugin(**arguments)

                with patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    wraps=load_plugin_runtime_providers,
                ) as load:
                    result = _invoke(
                        fixture,
                        child=child,
                        text_inputs=("local fixture",),
                        pre_provider_revalidation=checkpoint,
                    )
                self.assertEqual(load.call_count, 1)
                self.assertEqual(result.invocation_state == "succeeded", change == "none")
                self.assertEqual(fixture.provider_call_count, int(change == "none"))

    def test_typed_sink_rejects_parent_origin_mismatch_before_handler(self) -> None:
        origin_pairs = (
            (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
            (LOCAL_HTTP_COMMAND_ORIGIN, LOCAL_CLI_COMMAND_ORIGIN),
            ("internal.fixture.bound_parent", LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for prepared_origin, expected_origin in origin_pairs:
            with (
                self.subTest(
                    prepared_origin=prepared_origin,
                    expected_origin=expected_origin,
                ),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_model_embedding_fixture(Path(tmpdir))
                child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
                runtime = load_plugin_runtime_providers(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                )
                request = bound_invocations._host_authored_request(
                    child=child,
                    text_inputs=("must not reach handler",),
                )
                prepared = bound_invocations._prepared_child_invocation(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime=runtime,
                    child=child,
                    request=request,
                    command_origin=prepared_origin,
                    vault=None,
                )

                result = bound_invocations._invoke_typed_model_embedding_provider(
                    prepared,
                    expected_command_origin=expected_origin,
                )

                self.assertEqual(result.invocation_state, "command_denied")
                self.assertIsNone(result.response_envelope)
                self.assertEqual(fixture.provider_call_count, 0)

    def test_exact_query_child_preserves_local_and_unfamiliar_parent_origins(self) -> None:
        for command_origin in (
            "internal.fixture.bound_parent",
            LOCAL_CLI_COMMAND_ORIGIN,
            LOCAL_HTTP_COMMAND_ORIGIN,
        ):
            with (
                self.subTest(command_origin=command_origin),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_model_embedding_fixture(Path(tmpdir))
                grant_embedding_authority(fixture)
                child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
                checkpoints: list[tuple[tuple[str, ...], int]] = []

                def revalidate(
                    *,
                    fixture: ModelEmbeddingProviderFixture = fixture,
                    checkpoints: list[tuple[tuple[str, ...], int]] = checkpoints,
                ) -> None:
                    checkpoints.append(
                        (embedding_event_types(fixture), fixture.provider_call_count)
                    )

                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("alpha", "longer input"),
                    command_origin=command_origin,
                    pre_provider_revalidation=revalidate,
                )

                self.assertIs(type(result), _BoundModelEmbeddingInvocationResult)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(result.invocation_reason, _BOUND_EMBEDDING_SUCCEEDED_REASON)
                self.assertIsNotNone(result.response)
                assert result.response is not None
                self.assertEqual(
                    result.response.float_vectors,
                    (
                        (1.0, 5.0, 1.0, 1.0),
                        (2.0, 12.0, 1.0, 1.0),
                    ),
                )
                self.assertEqual(
                    checkpoints,
                    [((MODEL_EMBEDDING_STARTED_EVENT_TYPE,), 0)],
                )
                self.assertEqual(fixture.provider_call_count, 1)
                self.assertEqual(
                    embedding_event_types(fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                    ),
                )
                embedding_events = tuple(
                    event
                    for event in all_events(fixture)
                    if event.event_type
                    in (MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_COMPLETED_EVENT_TYPE)
                )
                trace_events = tuple(
                    event
                    for event in all_events(fixture)
                    if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                )
                self.assertEqual(len(trace_events), 1)
                self.assertEqual(
                    {
                        embedding_events[0].payload["invocation_id"],
                        embedding_events[1].payload["invocation_id"],
                        trace_events[0].payload["invocation_id"],
                    },
                    {embedding_events[0].payload["invocation_id"]},
                )
                self.assertEqual(embedding_events[0].payload["command_origin"], command_origin)
                for event in embedding_events:
                    self.assertFalse(event.payload["payload_persisted"])
                    self.assertFalse(event.payload["response_data_persisted"])
                    self.assertFalse(
                        forbidden_payload_key_present(
                            event.payload,
                            forbidden=frozenset(
                                {
                                    "content_hash",
                                    "input",
                                    "provider_body",
                                    "purpose",
                                    "text",
                                    "vector",
                                    "vectors",
                                }
                            ),
                        )
                    )
                self.assertNotIn(
                    b"longer input",
                    database_path(fixture.app_home).read_bytes(),
                )
                self.assertNotIn("alpha", repr(result))
                self.assertNotIn("longer input", repr(result))

    def test_exact_children_preserve_internal_relevance_parent_origins(self) -> None:
        cases = (
            (INTERNAL_RELEVANCE_QUERY_COMMAND_ORIGIN, MODEL_EMBED_QUERY_PURPOSE),
            (
                INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                MODEL_EMBED_DOCUMENT_PURPOSE,
            ),
        )
        for command_origin, purpose in cases:
            with (
                self.subTest(command_origin=command_origin),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_model_embedding_fixture(Path(tmpdir))
                grant_embedding_authority(fixture)

                result = _invoke(
                    fixture,
                    child=_child(fixture, purpose=purpose),
                    text_inputs=("sealed parent operation",),
                    command_origin=command_origin,
                )

                self.assertEqual(result.invocation_state, "succeeded")
                embedding_events = tuple(
                    event
                    for event in all_events(fixture)
                    if event.event_type
                    in (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                    )
                )
                self.assertEqual(len(embedding_events), 2)
                self.assertEqual(
                    embedding_events[0].payload["command_origin"],
                    command_origin,
                )

    def test_document_child_injects_its_exact_purpose_without_plugin_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_DOCUMENT_PURPOSE)

            result = _invoke(
                fixture,
                child=child,
                text_inputs=("document",),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            assert result.response is not None
            self.assertEqual(result.response.float_vectors, ((1.0, 8.0, 2.0, 1.0),))

    def test_generic_trace_failure_does_not_suppress_valid_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            with patch.object(
                bound_invocations,
                "record_bound_embedding_trace",
                side_effect=RuntimeError("injected trace failure"),
            ) as trace:
                result = _invoke(
                    fixture,
                    child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                    text_inputs=("private",),
                )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIsNotNone(result.response)
            self.assertEqual(fixture.provider_call_count, 1)
            trace.assert_called_once()
            self.assertFalse(
                any(
                    event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                    for event in all_events(fixture)
                )
            )

    def test_missing_exact_grant_denies_before_request_validation_or_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            with patch.object(ModelEmbeddingRequest, "from_payload") as validate_request:
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("must remain undisclosed",),
                )

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertEqual(
                result.invocation_reason,
                _BOUND_EMBEDDING_AUTHORITY_DENIED_REASON,
            )
            self.assertIsNone(result.response)
            validate_request.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_invalid_host_input_or_origin_never_starts_or_invokes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)

            invalid_request = _invoke(
                fixture,
                child=child,
                text_inputs=(object(),),  # type: ignore[arg-type]
            )
            self.assertEqual(invalid_request.invocation_state, "request_invalid")
            self.assertEqual(
                invalid_request.invocation_reason,
                _BOUND_EMBEDDING_REQUEST_INVALID_REASON,
            )
            for origin in ("", " padded", "padded ", None, 42):
                with self.subTest(origin=origin):
                    invalid_origin = _invoke(
                        fixture,
                        child=child,
                        text_inputs=("undisclosed",),
                        command_origin=origin,
                    )
                    self.assertEqual(invalid_origin.invocation_state, "unavailable")
                    self.assertEqual(
                        invalid_origin.invocation_reason, _BOUND_EMBEDDING_UNAVAILABLE_REASON
                    )
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_pre_provider_denial_records_failure_without_invoking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)

            def revoke() -> str:
                self.assertEqual(
                    embedding_event_types(fixture),
                    (MODEL_EMBEDDING_STARTED_EVENT_TYPE,),
                )
                self.assertEqual(fixture.provider_call_count, 0)
                revoke_embedding_authority(fixture)
                return "authority_denied"

            result = _invoke(
                fixture,
                child=child,
                text_inputs=("not disclosed",),
                pre_provider_revalidation=revoke,
            )

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_child_revocation_inside_successful_outer_checkpoint_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)

            def revoke_without_reporting_outer_failure() -> None:
                self.assertEqual(
                    embedding_event_types(fixture),
                    (MODEL_EMBEDDING_STARTED_EVENT_TYPE,),
                )
                self.assertEqual(fixture.provider_call_count, 0)
                revoke_embedding_authority(fixture)

            result = _invoke(
                fixture,
                child=child,
                text_inputs=("not disclosed",),
                command_origin="internal.fixture.bound_parent",
                pre_provider_revalidation=revoke_without_reporting_outer_failure,
            )

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_outer_revalidation_is_retained_by_the_typed_provider_membrane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            current = [True]
            guard_results: list[bool] = []

            def typed_sink(
                _prepared: object,
                *,
                expected_command_origin: str,
                operation_authority_guard,
                before_provider_dispatch,
                _after_dispatch_child_check,
            ) -> object:
                self.assertEqual(expected_command_origin, LOCAL_CLI_COMMAND_ORIGIN)
                self.assertIsNone(before_provider_dispatch)
                self.assertIsNone(_after_dispatch_child_check)
                current[0] = False
                guard_results.append(operation_authority_guard())
                raise RuntimeError("stop before provider dispatch")

            with patch.object(
                bound_invocations,
                "_invoke_typed_model_embedding_provider",
                side_effect=typed_sink,
            ):
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("not disclosed",),
                    pre_provider_revalidation=lambda: None if current[0] else "unavailable",
                )

            self.assertEqual(guard_results, [False])
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(fixture.provider_call_count, 0)

    def test_typed_provider_guard_rechecks_retained_child_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            guard_results: list[bool] = []

            def typed_sink(
                _prepared: object,
                *,
                expected_command_origin: str,
                operation_authority_guard,
                before_provider_dispatch,
                _after_dispatch_child_check,
            ) -> object:
                self.assertEqual(expected_command_origin, LOCAL_CLI_COMMAND_ORIGIN)
                self.assertIsNone(before_provider_dispatch)
                self.assertIsNone(_after_dispatch_child_check)
                guard_results.append(operation_authority_guard())
                revoke_embedding_authority(fixture)
                guard_results.append(operation_authority_guard())
                raise RuntimeError("stop before retained provider effect")

            with patch.object(
                bound_invocations,
                "_invoke_typed_model_embedding_provider",
                side_effect=typed_sink,
            ):
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("not disclosed",),
                )

            self.assertEqual(guard_results, [True, False])
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(fixture.provider_call_count, 0)

    def test_runtime_drift_after_started_fails_before_callback_or_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            runtime = load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )
            callback = Mock(return_value=None)
            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                side_effect=(runtime, type(runtime).empty()),
            ):
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("not disclosed",),
                    pre_provider_revalidation=callback,
                )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            callback.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_malformed_stored_scope_fails_closed_before_request_or_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            with closing(connect_database(database_path(fixture.app_home))) as connection:
                connection.execute(
                    """
                    UPDATE scoped_permission_grants
                    SET authority_scope_json = '{}'
                    WHERE caller_plugin_id = ?
                      AND capability_name = 'model.embed'
                    """,
                    (FIXTURE_CALLER_PLUGIN_ID,),
                )
                connection.commit()

            with patch.object(ModelEmbeddingRequest, "from_payload") as validate_request:
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("not disclosed",),
                )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            validate_request.assert_not_called()
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(embedding_event_types(fixture), ())

    def test_wrong_fingerprint_and_malformed_response_are_never_released(self) -> None:
        for behavior in ("wrong_fingerprint", "malformed_response"):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_model_embedding_fixture(Path(tmpdir), behavior=behavior)
                grant_embedding_authority(fixture)

                result = _invoke(
                    fixture,
                    child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                    text_inputs=("private",),
                )

                self.assertEqual(result.invocation_state, "response_invalid")
                self.assertEqual(
                    result.invocation_reason,
                    _BOUND_EMBEDDING_RESPONSE_INVALID_REASON,
                )
                self.assertIsNone(result.response)
                self.assertEqual(fixture.provider_call_count, 1)
                self.assertEqual(
                    embedding_event_types(fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
                    ),
                )

    def test_provider_exception_is_outcome_unknown_and_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir), behavior="raises")
            grant_embedding_authority(fixture)

            result = _invoke(
                fixture,
                child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                text_inputs=("private",),
            )

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(
                result.invocation_reason,
                _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )
            trace = tuple(
                event
                for event in all_events(fixture)
                if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            )[-1]
            self.assertEqual(trace.payload["invocation_state"], "provider_failed")
            self.assertEqual(
                trace.payload["invocation_reason"],
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )

    def test_unexpected_typed_sink_exception_is_sanitized_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            with patch.object(
                bound_invocations,
                "_invoke_typed_model_embedding_provider",
                side_effect=RuntimeError("unexpected typed sink failure"),
            ):
                result = _invoke(
                    fixture,
                    child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                    text_inputs=("private",),
                )

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(
                result.invocation_reason,
                _BOUND_EMBEDDING_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )
            self.assertFalse(
                any(
                    event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                    for event in all_events(fixture)
                )
            )

    def test_typed_sink_pre_effect_denial_is_not_labeled_provider_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            runtime = load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )
            request = bound_invocations._host_authored_request(
                child=child,
                text_inputs=("must not reach handler",),
            )
            prepared = bound_invocations._prepared_child_invocation(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime=runtime,
                child=child,
                request=request,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=None,
            )
            denied = bound_invocations._invoke_typed_model_embedding_provider(
                prepared,
                expected_command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            with patch.object(
                bound_invocations,
                "_invoke_typed_model_embedding_provider",
                return_value=denied,
            ):
                result = _invoke(
                    fixture,
                    child=child,
                    text_inputs=("private",),
                )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertEqual(result.invocation_reason, _BOUND_EMBEDDING_UNAVAILABLE_REASON)
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )
            terminal = tuple(
                event
                for event in all_events(fixture)
                if event.event_type == MODEL_EMBEDDING_FAILED_EVENT_TYPE
            )[-1]
            self.assertEqual(
                terminal.payload["terminal_reason"],
                MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            )
            self.assertIsNone(terminal.payload["provider_error_type"])
            self.assertIsNone(terminal.payload["provider_error_reason"])
            trace = tuple(
                event
                for event in all_events(fixture)
                if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            )[-1]
            self.assertEqual(trace.payload["invocation_state"], "unavailable")
            self.assertIsNone(trace.payload["provider_error_type"])
            self.assertIsNone(trace.payload["provider_error_reason"])

    def test_typed_sink_contract_anomaly_is_not_labeled_provider_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            with patch.object(
                bound_invocations,
                "_invoke_typed_model_embedding_provider",
                return_value=object(),
            ):
                result = _invoke(
                    fixture,
                    child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                    text_inputs=("private",),
                )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response)
            self.assertEqual(fixture.provider_call_count, 0)
            terminal = tuple(
                event
                for event in all_events(fixture)
                if event.event_type == MODEL_EMBEDDING_FAILED_EVENT_TYPE
            )[-1]
            self.assertEqual(
                terminal.payload["terminal_reason"],
                MODEL_EMBEDDING_REVALIDATION_UNAVAILABLE_REASON,
            )
            self.assertIsNone(terminal.payload["provider_error_type"])
            self.assertIsNone(terminal.payload["provider_error_reason"])

    def test_started_or_terminal_fact_uncertainty_suppresses_provider_or_response(self) -> None:
        cases = ("started", "terminal")
        for uncertain_fact in cases:
            with (
                self.subTest(uncertain_fact=uncertain_fact),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_model_embedding_fixture(Path(tmpdir))
                grant_embedding_authority(fixture)
                target = (
                    "record_model_embedding_started_event"
                    if uncertain_fact == "started"
                    else "record_model_embedding_terminal_event"
                )
                with patch.object(
                    bound_invocations.embedding_invocation_events,
                    target,
                    side_effect=TransactionOutcomeUnknownError("injected uncertainty"),
                ):
                    result = _invoke(
                        fixture,
                        child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                        text_inputs=("private",),
                    )

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertIsNone(result.response)
                self.assertEqual(
                    fixture.provider_call_count,
                    0 if uncertain_fact == "started" else 1,
                )

    def test_known_fact_write_failure_is_unavailable_without_response(self) -> None:
        for failed_fact in ("started", "terminal"):
            with self.subTest(failed_fact=failed_fact), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_model_embedding_fixture(Path(tmpdir))
                grant_embedding_authority(fixture)
                target = (
                    "record_model_embedding_started_event"
                    if failed_fact == "started"
                    else "record_model_embedding_terminal_event"
                )
                with patch.object(
                    bound_invocations.embedding_invocation_events,
                    target,
                    side_effect=RuntimeError("known injected failure"),
                ):
                    result = _invoke(
                        fixture,
                        child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                        text_inputs=("private",),
                    )

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertIsNone(result.response)
                self.assertEqual(
                    fixture.provider_call_count,
                    0 if failed_fact == "started" else 1,
                )

    def test_provider_base_exception_propagates_after_started_prefix(self) -> None:
        class _InjectedCancellation(BaseException):
            pass

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            with (
                patch.object(
                    bound_invocations,
                    "_invoke_typed_model_embedding_provider",
                    side_effect=_InjectedCancellation,
                ),
                self.assertRaises(_InjectedCancellation),
            ):
                _invoke(
                    fixture,
                    child=_child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE),
                    text_inputs=("private",),
                )

            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (MODEL_EMBEDDING_STARTED_EVENT_TYPE,),
            )

    def test_carrier_rejects_scope_or_purpose_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))
            child = _child(fixture, purpose=MODEL_EMBED_QUERY_PURPOSE)
            nearby_scope = ModelEmbeddingAuthorityScope.from_parts(
                provider_id=child.binding.provider_id,
                provider_plugin_id=child.binding.provider_plugin_id,
                provider_class=child.binding.provider_class,
                model_id="nearby.model.v1",
                vector_space_digest=child.binding.vector_space_digest,
                data_egress_class=child.binding.data_egress_class,
                connection_type_id=child.binding.connection_type_id,
            )

            with self.assertRaisesRegex(ValueError, "^Bound model embedding unavailable\\.$"):
                _PresealedModelEmbeddingChild(
                    binding=child.binding,
                    authority_scope=nearby_scope,
                    purpose=MODEL_EMBED_QUERY_PURPOSE,
                )
            with self.assertRaisesRegex(ValueError, "^Bound model embedding unavailable\\.$"):
                _PresealedModelEmbeddingChild(
                    binding=child.binding,
                    authority_scope=child.authority_scope,
                    purpose="provider_selected",
                )


def _child(
    fixture: ModelEmbeddingProviderFixture,
    *,
    purpose: str,
) -> _PresealedModelEmbeddingChild:
    runtime = load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )
    binding = resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )
    scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_class=binding.provider_class,
        model_id=binding.model_id,
        vector_space_digest=binding.vector_space_digest,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
    )
    return _PresealedModelEmbeddingChild(
        binding=binding,
        authority_scope=scope,
        purpose=purpose,
    )


def _invoke(
    fixture: ModelEmbeddingProviderFixture,
    *,
    child: _PresealedModelEmbeddingChild,
    text_inputs: tuple[str, ...],
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    pre_provider_revalidation=lambda: None,
) -> _BoundModelEmbeddingInvocationResult:
    return _invoke_presealed_model_embedding(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        child=child,
        text_inputs=text_inputs,
        command_origin=command_origin,
        vault=None,
        pre_provider_revalidation=pre_provider_revalidation,
    )


if __name__ == "__main__":
    unittest.main()
