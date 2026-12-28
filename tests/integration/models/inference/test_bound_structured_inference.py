from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.models.inference import bound_invocations as bound
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    ModelInferenceStructuredResponse,
)
from tests.integration.models.inference.test_bound_model_inference_invocations import (
    _loaded_runtime,
    _model_events,
    _patch_runtime_loader,
    _revoke,
    _runtime_with_model_contract_sidecars,
    _runtime_with_model_handler,
    _temporary_fixture,
)

_SCHEMA = '{"additionalProperties":false,"properties":{"keep":{"type":"boolean"}},"required":["keep"],"type":"object"}'
_VALUE = '{"keep":false}'


@contextmanager
def _structured_fixture(*, grant: bool = True):
    with _temporary_fixture(grant=grant) as fixture:
        sidecar = replace(
            fixture.child.provider_contract,
            contract_id=MODEL_INFER_STRUCTURED_CONTRACT_ID,
            contract_digest=MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
        )
        fixture = replace(fixture, child=replace(fixture.child, provider_contract=sidecar))
        with _loaded_runtime(fixture) as runtime:
            yield fixture, _runtime_with_model_contract_sidecars(runtime, sidecars=(sidecar,))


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
    def test_exact_complete_result_uses_unchanged_leaf_grant_and_content_free_facts(self):
        with _structured_fixture() as (fixture, runtime):
            captured = []

            def handler(request):
                captured.append(request.payload)
                return _complete()

            with _patch_runtime_loader(_runtime_with_model_handler(runtime, handler)):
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
        with _structured_fixture() as (fixture, runtime):
            for response in responses:
                with (
                    self.subTest(response=response),
                    _patch_runtime_loader(
                        _runtime_with_model_handler(
                            runtime, lambda _request, response=response: response
                        )
                    ),
                ):
                    result = _invoke(fixture)
                    self.assertEqual(result.invocation_state, "response_invalid")
                    self.assertIsNone(result.response)
                    self.assertEqual(
                        _model_events(fixture)[-1].payload["terminal_state"], "response_invalid"
                    )

    def test_missing_and_checkpoint_revoked_grants_stop_before_provider(self):
        for grant in (False, True):
            with self.subTest(grant=grant), _structured_fixture(grant=grant) as (fixture, runtime):
                called = []
                runtime = _runtime_with_model_handler(
                    runtime, lambda _request, called=called: called.append(True)
                )

                def checkpoint(fixture=fixture):
                    _revoke(fixture)

                with _patch_runtime_loader(runtime):
                    result = _invoke(fixture, pre_provider_revalidation=checkpoint)
                self.assertEqual(result.invocation_state, "authority_denied")
                self.assertIsNone(result.response)
                self.assertEqual(called, [])
                self.assertEqual(len(_model_events(fixture)), int(grant))

    def test_claim_and_settlement_own_two_writers_without_raw_helper_sessions(self):
        from branespace.app.services.operational_failures import fallback

        with _structured_fixture() as (fixture, runtime):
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
                _patch_runtime_loader(runtime),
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

        with _structured_fixture() as (fixture, runtime):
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
                _patch_runtime_loader(runtime),
                patch.object(bound.model_invocation_events, "_model_fact_transaction", owned),
                patch.object(DeferredStorageSession, "admitted_transaction", lost_commit),
                patch.object(type(provider), "phase_session", lost_cleanup),
            ):
                result = _invoke(fixture)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(len(calls), target - 1)
            self.assertEqual(len(_model_events(fixture)), target)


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


if __name__ == "__main__":
    unittest.main()
