from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from branespace.app.services.models.inference import bound_invocations as bound
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    ModelInferenceStructuredResponse,
)
from branespace.kernel.domain.models.model_invocations import (
    ModelInvocationValidationError,
    model_invocation_terminal_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.models.inference.test_bound_model_inference_invocations import (
    _borrow_runtime,
    _build_fixture,
    _model_events,
    _revoke,
    _runtime_with_model_contract_sidecars,
    _runtime_with_model_handler,
)
from tests.integration.models.inference.test_model_invocations_domain import terminal_kwargs

_SCHEMA = '{"additionalProperties":false,"properties":{"keep":{"type":"boolean"}},"required":["keep"],"type":"object"}'
_VALUE = '{"keep":false}'


def _structured_fixture(test, root: Path, *, grant: bool = True):
    fixture = _build_fixture(root, grant=grant)
    sidecar = replace(
        fixture.child.provider_contract,
        contract_id=MODEL_INFER_STRUCTURED_CONTRACT_ID,
        contract_digest=MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    )
    fixture = replace(fixture, child=replace(fixture.child, provider_contract=sidecar))
    runtime = _borrow_runtime(
        test,
        bound.load_plugin_runtime_providers(
            home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
        ),
    )
    runtime = _runtime_with_model_contract_sidecars(runtime, sidecars=(sidecar,))
    return fixture, runtime


def _invoke(fixture, **overrides):
    args = dict(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        child=fixture.child,
        text_inputs=("retention instruction", "original ordered input"),
        result_schema_canonical_json=_SCHEMA,
        max_result_bytes=128,
        max_output_tokens=768,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        vault=None,
        pre_provider_revalidation=lambda: None,
    )
    args.update(overrides)
    return bound._invoke_presealed_structured_model_inference(**args)


def _complete(value=_VALUE):
    return {"schema_version": 1, "outcome": "complete", "value_canonical_json": value}


class BoundStructuredInferenceTests(unittest.TestCase):
    def test_joined_provider_entry_reads_after_claim_and_denies_revocation_or_read_failure(self):
        for revoked in (True, False):
            with self.subTest(revoked=revoked), tempfile.TemporaryDirectory() as directory:
                fixture, runtime = _structured_fixture(self, Path(directory))
                called = []
                runtime = _runtime_with_model_handler(
                    runtime, lambda _, called=called: called.append(True)
                )
                transaction = bound.model_invocation_events._model_fact_transaction
                writer_sessions, readers = [], []

                @contextmanager
                def claim(
                    current,
                    transaction=transaction,
                    writer_sessions=writer_sessions,
                    revoked=revoked,
                    fixture=fixture,
                ):
                    with transaction(current) as values:
                        writer_sessions.append(values[0])
                        yield values
                    if revoked:
                        _revoke(fixture)

                def parent(
                    session, readers=readers, writer_sessions=writer_sessions, revoked=revoked
                ):
                    session.require_coherent_read()
                    readers.append(session)
                    self.assertEqual(len(writer_sessions), 1)
                    self.assertIsNot(session, writer_sessions[0])
                    if not revoked:
                        raise OSError("fixture current read failed")

                with (
                    patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                    patch.object(bound.model_invocation_events, "_model_fact_transaction", claim),
                ):
                    result = _invoke(fixture, pre_provider_read_revalidation=parent)
                self.assertEqual(
                    result.invocation_state, "authority_denied" if revoked else "unavailable"
                )
                self.assertEqual(len(readers), 1)
                self.assertEqual(called, [])
                self.assertEqual(len(_model_events(fixture)), 1)

    def test_host_reserved_invocation_identity_reaches_the_actual_model_events(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            calls = []

            def handler(_request):
                calls.append(True)
                return _complete()

            selected = str(uuid4())
            with patch.object(
                bound,
                "load_plugin_runtime_providers",
                return_value=_runtime_with_model_handler(runtime, handler),
            ):
                result = _invoke(fixture, invocation_id=selected)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(len(calls), 1)
                self.assertEqual(
                    [event.payload["invocation_id"] for event in _model_events(fixture)],
                    [selected, selected],
                )
                result = _invoke(fixture)
                self.assertEqual(result.invocation_state, "succeeded")
            events = _model_events(fixture)
            generated = events[-1].payload["invocation_id"]
            self.assertEqual(str(UUID(generated)), generated)
            self.assertNotEqual(generated, selected)
            self.assertEqual(events[-2].payload["invocation_id"], generated)
            self.assertEqual(len(calls), 2)

    def test_invalid_host_invocation_identity_fails_before_currentness_events_or_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, _runtime = _structured_fixture(self, Path(directory))
            for identity in ("", "not-a-uuid", "AA000000-0000-4000-8000-000000000001", 1, False):
                with (
                    self.subTest(identity=identity),
                    patch.object(bound, "_inspect_current_inference_child") as inspect,
                    patch.object(bound, "_invoke_typed_model_inference_provider") as invoke,
                ):
                    result = _invoke(fixture, invocation_id=identity)
                    self.assertEqual(result.invocation_state, "unavailable")
                    self.assertIsNone(result.response)
                    inspect.assert_not_called()
                    invoke.assert_not_called()
                    self.assertEqual(_model_events(fixture), ())

    def test_structured_terminal_schema_and_fixed_reasons_round_trip(self):
        for outcome in ("max_output_tokens", "provider_stopped", "refused"):
            with self.subTest(outcome=outcome):
                kwargs = terminal_kwargs("failed") | {
                    "request_schema_id": MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
                    "response_schema_id": MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
                    "terminal_reason": f"model_result_{outcome}",
                    "provider_error_type": None,
                    "provider_error_reason": None,
                    "response_error": None,
                }
                fact = model_invocation_terminal_payload(**kwargs)
                self.assertEqual(parse_model_invocation_terminal_payload(fact), fact)
                with self.assertRaises(ModelInvocationValidationError):
                    model_invocation_terminal_payload(
                        **(kwargs | {"response_schema_id": "model.infer.response.v1"})
                    )

    def test_exact_complete_result_uses_unchanged_leaf_grant_and_content_free_facts(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            captured = []

            def handler(request):
                captured.append(request.payload)
                return _complete()

            with patch.object(
                bound,
                "load_plugin_runtime_providers",
                return_value=_runtime_with_model_handler(runtime, handler),
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIs(type(result.response), ModelInferenceStructuredResponse)
            self.assertEqual(result.response.value, {"keep": False})
            self.assertEqual(len(captured), 1)
            self.assertEqual(
                tuple(block["text"] for block in captured[0]["input"]),
                ("retention instruction", "original ordered input"),
            )
            self.assertEqual(captured[0]["generation"], {"max_output_tokens": 768})
            self.assertEqual(captured[0]["result_schema"]["schema_canonical_json"], _SCHEMA)
            events = _model_events(fixture)
            self.assertEqual(len(events), 2)
            self.assertEqual(events[-1].payload["terminal_state"], "completed")
            for event in events:
                self.assertEqual(
                    event.payload["request_schema_id"], MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID
                )
                self.assertEqual(
                    event.payload["response_schema_id"], MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
                )
                self.assertEqual(
                    event.payload["authority_scope_schema_id"],
                    fixture.child.authority_scope.schema_id,
                )
                self.assertNotIn("original ordered input", repr(event.payload))
                self.assertNotIn(_SCHEMA, repr(event.payload))
                self.assertNotIn(_VALUE, repr(event.payload))

    def test_noncomplete_envelopes_have_known_model_failure_and_no_result(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            for outcome in ("max_output_tokens", "provider_stopped", "refused"):
                with self.subTest(outcome=outcome):
                    response = {"schema_version": 1, "outcome": outcome}
                    calls = []

                    def handler(_request, response=response, calls=calls):
                        calls.append(True)
                        return response

                    with (
                        patch.object(
                            bound,
                            "load_plugin_runtime_providers",
                            return_value=_runtime_with_model_handler(runtime, handler),
                        ),
                        patch.object(
                            bound.model_invocation_events, "record_bound_inference_trace"
                        ) as trace,
                    ):
                        result = _invoke(fixture)
                    self.assertEqual(result.invocation_state, outcome)
                    self.assertIsNone(result.response)
                    self.assertEqual(len(calls), 1)
                    fact = _model_events(fixture)[-1]
                    self.assertEqual(fact.payload["terminal_state"], "failed")
                    self.assertEqual(fact.payload["terminal_reason"], f"model_result_{outcome}")
                    self.assertIsNone(fact.payload["provider_error_reason"])
                    self.assertIsNone(fact.payload["response_error"])
                    # Valid handler envelope is distinct from successful structured result.
                    self.assertEqual(trace.call_args.args[1].invocation_state, "succeeded")

    def test_schema_mismatch_and_invalid_envelopes_do_not_release_result(self):
        responses = (
            _complete('{"keep":"false"}'),
            _complete('{"extra":true,"keep":false}'),
            _complete('{"keep":true,"keep":false}'),
            _complete('{"keep": false}'),
            _complete('```json\n{"keep":false}\n```'),
            {"schema_version": 1, "outcome": "refused", "value_canonical_json": _VALUE},
            {"schema_version": 1, "output": [{"type": "text", "text": _VALUE}]},
        )
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            for response in responses:
                with (
                    self.subTest(response=response),
                    patch.object(
                        bound,
                        "load_plugin_runtime_providers",
                        return_value=_runtime_with_model_handler(
                            runtime, lambda _request, response=response: response
                        ),
                    ),
                ):
                    result = _invoke(fixture)
                    self.assertEqual(result.invocation_state, "response_invalid")
                    self.assertIsNone(result.response)
                    self.assertEqual(
                        _model_events(fixture)[-1].payload["terminal_state"], "response_invalid"
                    )

    def test_result_byte_limit_and_trace_identity_are_checked_against_exact_request(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            responses = (
                (_complete(), {"max_result_bytes": 1}),
                (
                    _complete()
                    | {
                        "provider_trace": {
                            "provider_id": fixture.child.provider.provider_id,
                            "provider_plugin_id": fixture.child.provider.provider_plugin_id,
                            "request_schema": "model.infer.request.v1",
                            "response_schema": "model.infer.response.v1",
                        }
                    },
                    {},
                ),
            )
            for response, overrides in responses:
                with (
                    self.subTest(overrides=overrides),
                    patch.object(
                        bound,
                        "load_plugin_runtime_providers",
                        return_value=_runtime_with_model_handler(
                            runtime, lambda _request, response=response: response
                        ),
                    ),
                ):
                    result = _invoke(fixture, **overrides)
                    self.assertEqual(result.invocation_state, "response_invalid")
                    self.assertIsNone(result.response)

    def test_missing_exact_structured_sidecar_stops_before_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            called = []
            runtime = _runtime_with_model_contract_sidecars(runtime, sidecars=())
            runtime = _runtime_with_model_handler(
                runtime, lambda _request, called=called: called.append(True)
            )
            with patch.object(bound, "load_plugin_runtime_providers", return_value=runtime):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "unavailable")
            self.assertEqual(called, [])
            self.assertEqual(_model_events(fixture), ())

    def test_missing_and_checkpoint_revoked_grants_stop_before_provider(self):
        for grant in (False, True):
            with self.subTest(grant=grant), tempfile.TemporaryDirectory() as directory:
                fixture, runtime = _structured_fixture(self, Path(directory), grant=grant)
                called = []
                runtime = _runtime_with_model_handler(
                    runtime, lambda _request, called=called: called.append(True)
                )

                def checkpoint(fixture=fixture):
                    _revoke(fixture)

                with patch.object(bound, "load_plugin_runtime_providers", return_value=runtime):
                    result = _invoke(fixture, pre_provider_revalidation=checkpoint)
                self.assertEqual(result.invocation_state, "authority_denied")
                self.assertIsNone(result.response)
                self.assertEqual(called, [])
                self.assertEqual(len(_model_events(fixture)), int(grant))

    def test_invalid_schema_and_wrong_callback_do_not_fallback_to_ordinary(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            called = []
            runtime = _runtime_with_model_handler(
                runtime, lambda _request, called=called: called.append(True)
            )
            with patch.object(bound, "load_plugin_runtime_providers", return_value=runtime):
                self.assertEqual(
                    _invoke(fixture, result_schema_canonical_json="{}").invocation_state,
                    "request_invalid",
                )
                ordinary = bound._invoke_presealed_model_inference(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    child=fixture.child,
                    text_inputs=("ordinary callback",),
                    max_output_tokens=768,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    pre_provider_revalidation=lambda: None,
                )
            self.assertEqual(ordinary.invocation_state, "request_invalid")
            self.assertEqual(called, [])
            self.assertEqual(_model_events(fixture), ())

    def test_claim_and_settlement_own_two_writers_without_raw_helper_sessions(self):
        from branespace.app.services.operational_failures import fallback

        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            runtime = _runtime_with_model_handler(runtime, lambda request: _complete())
            provider = runtime._publication_metadata.storage_provider
            original, scopes = bound.model_invocation_events._model_fact_transaction, []

            @contextmanager
            def owned(current):
                with (
                    patch.object(
                        type(provider), "session", side_effect=AssertionError("raw helper")
                    ),
                    original(current) as values,
                ):
                    scopes.append(values[1])
                    yield values

            with (
                patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                patch.object(bound.model_invocation_events, "_model_fact_transaction", owned),
                patch.object(
                    fallback, "_capture_prior_in_history", wraps=fallback._capture_prior_in_history
                ) as prior,
            ):
                result = _invoke(fixture)
            prior.assert_not_called()
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(len(scopes), 2)
            self.assertIsNot(scopes[0], scopes[1])
            self.assertEqual(len(_model_events(fixture)), 2)

    def test_scoped_write_from_request_validation_rolls_back_before_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            handler = Mock(return_value=_complete())
            runtime = _runtime_with_model_handler(runtime, handler)
            provider = runtime._publication_metadata.storage_provider
            original = bound.model_invocation_events._model_fact_transaction
            build, active = bound._host_authored_request, []

            @contextmanager
            def owner(runtime):
                with original(runtime) as values:
                    active.append(values)
                    yield values

            def altered(**kwargs):
                request = build(**kwargs)
                session, scope = active[-1]
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type="fixture.validator.mutation",
                    actor_id=None,
                    source="fixture",
                    payload={},
                )
                return request

            with (
                patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                patch.object(bound.model_invocation_events, "_model_fact_transaction", owner),
                patch.object(bound, "_host_authored_request", altered),
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "unavailable")
            handler.assert_not_called()
            self.assertEqual(len(_model_events(fixture)), 0)
            with (
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                self.assertEqual(
                    session.events.list_events_by_type(
                        event_types=("fixture.validator.mutation",),
                    ),
                    (),
                )

    def test_actual_commit_or_cleanup_loss_withholds_claim_or_response_without_replay(self):
        for target, fault in (
            (stage, fault) for stage in (1, 2) for fault in ("commit", "cleanup")
        ):
            with self.subTest(target=target, fault=fault):
                self.assert_actual_storage_loss(target, fault)

    def assert_actual_storage_loss(self, target, fault):
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            calls, current = [], [0, False]

            def handler(request):
                calls.append(True)
                return _complete()

            runtime = _runtime_with_model_handler(runtime, handler)
            provider = runtime._publication_metadata.storage_provider
            original = bound.model_invocation_events._model_fact_transaction
            transaction, phase = (
                DeferredStorageSession.admitted_transaction,
                type(provider).phase_session,
            )

            @contextmanager
            def owned(runtime):
                current[0] += 1
                current[1] = True
                try:
                    with original(runtime) as values:
                        yield values
                finally:
                    current[1] = False

            @contextmanager
            def lost_commit(owner, **kwargs):
                selected = current == [target, True]
                with transaction(owner, **kwargs) as values:
                    yield values
                if selected and fault == "commit":
                    raise TransactionCommitOutcomeUnknownError(
                        "controlled commit acknowledgement loss"
                    )

            @contextmanager
            def lost_cleanup(selected_provider, **kwargs):
                selected = current == [target, True]
                with phase(selected_provider, **kwargs) as owner:
                    yield owner
                if selected and fault == "cleanup":
                    raise RuntimeError("controlled cleanup loss")

            with (
                patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                patch.object(bound.model_invocation_events, "_model_fact_transaction", owned),
                patch.object(DeferredStorageSession, "admitted_transaction", lost_commit),
                patch.object(type(provider), "phase_session", lost_cleanup),
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(len(calls), target - 1)
            self.assertEqual(len(_model_events(fixture)), target)

    def test_provider_and_terminal_uncertainty_never_retries_or_returns_a_result(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture, runtime = _structured_fixture(self, Path(directory))
            calls = []

            def handler(_request):
                calls.append(True)
                return _complete()

            runtime = _runtime_with_model_handler(runtime, handler)
            with (
                patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                patch.object(
                    bound.model_invocation_events,
                    "record_model_invocation_terminal_event_in_current_transaction",
                    side_effect=TransactionOutcomeUnknownError("uncertain"),
                ),
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(_model_events(fixture)), 1)
            with (
                patch.object(bound, "load_plugin_runtime_providers", return_value=runtime),
                patch.object(
                    bound,
                    "_invoke_typed_model_inference_provider",
                    side_effect=RuntimeError("unconfirmed provider call"),
                ) as dispatch,
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(dispatch.call_count, 1)


if __name__ == "__main__":
    unittest.main()


class BoundInvocationRuntimeLifetimeTests(unittest.TestCase):
    def variants(self):
        from branespace.app.services.models.embedding import bound_invocations as embedding

        common = dict(
            app_home=Path("/unused"),
            plugin_source_roots=(),
            child=object(),
            text_inputs=(),
            command_origin="local.cli",
            vault=None,
            pre_provider_revalidation=lambda: None,
        )
        yield (
            bound,
            bound._invoke_presealed_child,
            "_invoke_current_model_inference",
            common
            | {
                "artifact_inputs": (),
                "structured_result": None,
                "max_output_tokens": None,
            },
        )
        yield (
            embedding,
            embedding._invoke_presealed_model_embedding,
            "_invoke_current_model_embedding",
            common,
        )

    def test_all_fallback_runtimes_outlive_body_and_close_after_typed_result(self):
        for module, invoke, target, arguments in self.variants():
            with self.subTest(module=module.__name__):
                first, second = Mock(), Mock()
                result = module._bound_result("outcome_unknown")

                def body(*, _own_runtime, first=first, second=second, result=result, **_kwargs):
                    _own_runtime(first)
                    _own_runtime(second)
                    first.close.assert_not_called()
                    second.close.assert_not_called()
                    return result

                with patch.object(module, target, side_effect=body):
                    self.assertIs(invoke(**arguments), result)
                first.close.assert_called_once_with()
                second.close.assert_called_once_with()

    def test_cleanup_failure_preserves_actual_typed_outcome_without_replay(self):
        for module, invoke, target, arguments in self.variants():
            with self.subTest(module=module.__name__):
                runtime = Mock()
                runtime.close.side_effect = RuntimeError("private cleanup detail")
                result = module._bound_result("outcome_unknown")

                def body(*, _own_runtime, runtime=runtime, result=result, **_kwargs):
                    _own_runtime(runtime)
                    return result

                with (
                    patch.object(module, target, side_effect=body) as called,
                    self.assertLogs(
                        "branespace.app.runtime.storage.selection", level="WARNING"
                    ) as logs,
                ):
                    self.assertIs(invoke(**arguments), result)
                called.assert_called_once()
                runtime.close.assert_called_once_with()
                self.assertNotIn("private", " ".join(logs.output))

    def test_primary_exception_survives_owned_runtime_cleanup_failure(self):
        for module, invoke, target, arguments in self.variants():
            with self.subTest(module=module.__name__):
                failure = KeyboardInterrupt()
                runtime = Mock()
                runtime.close.side_effect = RuntimeError("private cleanup detail")

                def body(*, _own_runtime, runtime=runtime, failure=failure, **_kwargs):
                    _own_runtime(runtime)
                    raise failure

                with (
                    patch.object(module, target, side_effect=body),
                    self.assertRaises(KeyboardInterrupt) as caught,
                ):
                    invoke(**arguments)
                self.assertIs(caught.exception, failure)
                runtime.close.assert_called_once_with()
