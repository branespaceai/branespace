from __future__ import annotations

import gc
import tempfile
import unittest
import warnings
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.models.inference import bound_invocations
from branespace.app.services.models.inference.authority_commands import (
    revoke_model_inference_authority,
)
from branespace.app.services.models.inference.bound_invocations import (
    _BOUND_INFERENCE_AUTHORITY_DENIED_REASON,
    _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON,
    _BOUND_INFERENCE_REQUEST_INVALID_REASON,
    _BOUND_INFERENCE_SUCCEEDED_REASON,
    _BOUND_INFERENCE_UNAVAILABLE_REASON,
    _BoundModelInferenceInvocationResult,
    _invoke_presealed_model_inference,
    _PresealedModelInferenceChild,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
    _retention_dependency,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID
from tests.support.models.inference_provider import grant_scoped_model_infer


@dataclass(frozen=True)
class _Fixture:
    app_home: Path
    source_root: Path
    call_log: Path
    child: _PresealedModelInferenceChild

    @property
    def provider_call_count(self) -> int:
        if not self.call_log.exists():
            return 0
        return len(self.call_log.read_text(encoding="utf-8").splitlines())


class _FatalProbe(BaseException):
    pass


class BoundModelInferenceInvocationTests(unittest.TestCase):
    def test_published_child_loads_once_but_rechecks_revocation_and_changeback(self):
        for change in ("none", "revoke", "changeback"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                fixture = _build_fixture(Path(directory))

                def checkpoint(change=change, fixture=fixture):
                    if change == "revoke":
                        _revoke(fixture)
                    elif change == "changeback":
                        arguments = dict(
                            home=fixture.app_home,
                            plugin_source_roots=(fixture.source_root,),
                            plugin_id=fixture.child.caller_activation.plugin_id,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        )
                        disable_plugin(**arguments)
                        enable_plugin(**arguments)

                with patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    wraps=bound_invocations.load_plugin_runtime_providers,
                ) as load:
                    result = _invoke(fixture, checkpoint=checkpoint)
                self.assertEqual(load.call_count, 1)
                self.assertEqual(
                    result.invocation_state,
                    {
                        "none": "succeeded",
                        "revoke": "authority_denied",
                        "changeback": "unavailable",
                    }[change],
                )
                self.assertEqual(fixture.provider_call_count, int(change == "none"))

    def test_legacy_child_keeps_full_runtime_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = _build_fixture(Path(directory))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
            )
            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                return_value=replace(runtime, _publication_metadata=None),
            ) as load:
                self.assertEqual(_invoke(fixture).invocation_state, "succeeded")
            self.assertEqual(load.call_count, 3)
            arguments = dict(app_home=fixture.app_home, plugin_source_roots=(fixture.source_root,))
            previous = bound_invocations._inspect_current_inference_child(
                **arguments, child=fixture.child
            )
            copied = bound_invocations._inspect_current_inference_child(
                **arguments, child=replace(fixture.child), _previous=previous
            )
            self.assertEqual(copied.state, "unavailable")

    def test_exact_child_preserves_local_and_unfamiliar_parent_origins(self) -> None:
        for command_origin in (
            "internal.fixture.bound_parent",
            LOCAL_CLI_COMMAND_ORIGIN,
            LOCAL_HTTP_COMMAND_ORIGIN,
        ):
            with (
                self.subTest(command_origin=command_origin),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir))
                runtime = bound_invocations.load_plugin_runtime_providers(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                )
                contextual_sidecar = replace(
                    fixture.child.provider_contract,
                    contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
                    contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
                )
                multi_contract_runtime = _runtime_with_model_contract_sidecars(
                    runtime,
                    sidecars=(fixture.child.provider_contract, contextual_sidecar),
                )
                checkpoints: list[tuple[tuple[str, ...], int]] = []
                original_sink = bound_invocations._invoke_typed_model_inference_provider

                with (
                    patch.object(
                        bound_invocations,
                        "load_plugin_runtime_providers",
                        return_value=multi_contract_runtime,
                    ),
                    patch.object(
                        bound_invocations,
                        "_invoke_typed_model_inference_provider",
                        wraps=original_sink,
                    ) as sink,
                ):
                    result = _invoke(
                        fixture,
                        command_origin=command_origin,
                        text_inputs=("retention system prompt", "candidate memory"),
                        max_output_tokens=73,
                        checkpoint=lambda checkpoints=checkpoints, fixture=fixture: (
                            checkpoints.append(
                                (_model_event_types(fixture), fixture.provider_call_count)
                            )
                        ),
                    )

                self.assertIs(type(result), _BoundModelInferenceInvocationResult)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(result.invocation_reason, _BOUND_INFERENCE_SUCCEEDED_REASON)
                self.assertIsNotNone(result.response)
                assert result.response is not None
                self.assertEqual(result.response.text_outputs, ("retain",))
                self.assertEqual(checkpoints, [((MODEL_INVOCATION_STARTED_EVENT_TYPE,), 0)])
                events = _model_events(fixture)
                self.assertEqual(events[0].payload["command_origin"], command_origin)
                self.assertEqual(fixture.provider_call_count, 1)
                self.assertEqual(
                    _model_event_types(fixture),
                    (
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    ),
                )
                sink.assert_called_once()
                payload = sink.call_args.args[0].request_envelope.payload
                self.assertEqual(payload["model"]["requested_model_id"], RETENTION_MODEL_ID)
                self.assertEqual(payload["generation"], {"max_output_tokens": 73})
                self.assertEqual(
                    tuple(block["text"] for block in payload["input"]),
                    ("retention system prompt", "candidate memory"),
                )
                self.assertNotIn("retention system prompt", repr(result))
                self.assertNotIn("candidate memory", repr(result))
                database_bytes = database_path(fixture.app_home).read_bytes()
                self.assertNotIn(b"retention system prompt", database_bytes)
                self.assertNotIn(b"candidate memory", database_bytes)

    def test_missing_and_revoked_exact_grants_deny_before_content_or_provider(self) -> None:
        for grant_state in ("missing", "revoked"):
            with (
                self.subTest(grant_state=grant_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_fixture(Path(tmpdir), grant=False)
                if grant_state == "revoked":
                    _grant(fixture)
                    _revoke(fixture)

                result = _invoke(
                    fixture,
                    text_inputs=("must not be processed",),
                    command_origin="internal.fixture.bound_parent",
                )

                self.assertEqual(result.invocation_state, "authority_denied")
                self.assertEqual(
                    result.invocation_reason,
                    _BOUND_INFERENCE_AUTHORITY_DENIED_REASON,
                )
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(_model_event_types(fixture), ())
                self.assertNotIn(
                    b"must not be processed", database_path(fixture.app_home).read_bytes()
                )

    def test_invalid_request_or_origin_never_starts_or_invokes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            result = _invoke(fixture, text_inputs=(), max_output_tokens=True)

            self.assertEqual(result.invocation_state, "request_invalid")
            self.assertEqual(result.invocation_reason, _BOUND_INFERENCE_REQUEST_INVALID_REASON)
            for origin in ("", " padded", "padded ", None, 42):
                with self.subTest(origin=origin):
                    invalid_origin = _invoke(fixture, command_origin=origin)
                    self.assertEqual(invalid_origin.invocation_state, "unavailable")
                    self.assertEqual(
                        invalid_origin.invocation_reason, _BOUND_INFERENCE_UNAVAILABLE_REASON
                    )
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(_model_event_types(fixture), ())

    def test_outer_denial_and_final_child_revocation_prevent_egress(self) -> None:
        origin = "internal.fixture.bound_parent"
        cases = ("outer_denied", "grant_revoked")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))

                def checkpoint(*, case=case, fixture=fixture) -> str | None:
                    if case == "grant_revoked":
                        _revoke(fixture)
                        return None
                    return "authority_denied"

                result = _invoke(fixture, checkpoint=checkpoint, command_origin=origin)

                self.assertEqual(result.invocation_state, "authority_denied")
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(
                    _model_event_types(fixture), (MODEL_INVOCATION_STARTED_EVENT_TYPE,)
                )

    def test_outer_exception_and_escaped_coroutine_fail_closed_without_warning(self) -> None:
        async def escaped() -> None:
            return None

        for case in ("exception", "coroutine"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))

                def checkpoint(*, case=case):
                    if case == "exception":
                        raise RuntimeError("private outer diagnostic")
                    return escaped()

                result = _invoke(fixture, checkpoint=checkpoint)

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertEqual(result.invocation_reason, _BOUND_INFERENCE_UNAVAILABLE_REASON)
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(
                    _model_event_types(fixture),
                    (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
                )

    def test_runtime_identity_drift_is_denied_without_provider_egress(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )
            drifted = replace(
                runtime,
                activated_manifest_digests=tuple(
                    replace(
                        activation,
                        manifest_digest="sha256:" + ("9" * 64),
                    )
                    if activation == fixture.child.provider_activation
                    else activation
                    for activation in runtime.activated_manifest_digests
                ),
            )

            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                return_value=drifted,
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(_model_event_types(fixture), ())

            sidecar_cases = (
                (
                    "duplicate_exact_contract",
                    (fixture.child.provider_contract, fixture.child.provider_contract),
                    "unavailable",
                ),
                (
                    "wrong_steward",
                    (
                        replace(
                            fixture.child.provider_contract,
                            steward_plugin_id="ai.branespace.untrusted.models",
                        ),
                    ),
                    "unavailable",
                ),
                (
                    "wrong_contract_id",
                    (
                        replace(
                            fixture.child.provider_contract,
                            contract_id="model.infer.unsealed.v1",
                        ),
                    ),
                    "unavailable",
                ),
                (
                    "wrong_contract_digest",
                    (
                        replace(
                            fixture.child.provider_contract,
                            contract_digest="sha256:" + ("8" * 64),
                        ),
                    ),
                    "unavailable",
                ),
                (
                    "wrong_activated_manifest",
                    (
                        replace(
                            fixture.child.provider_contract,
                            activated_manifest_digest="sha256:" + ("7" * 64),
                        ),
                    ),
                    "authority_denied",
                ),
            )
            for case, sidecars, expected_state in sidecar_cases:
                with (
                    self.subTest(case=case),
                    patch.object(
                        bound_invocations,
                        "load_plugin_runtime_providers",
                        return_value=_runtime_with_model_contract_sidecars(
                            runtime,
                            sidecars=sidecars,
                        ),
                    ),
                ):
                    result = _invoke(fixture)

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(_model_event_types(fixture), ())

    def test_runtime_drift_during_outer_checkpoint_is_caught_before_egress(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )
            drifted_sidecar = replace(
                fixture.child.provider_contract,
                activated_manifest_digest="sha256:" + ("8" * 64),
            )
            drifted = replace(
                runtime,
                provider_contract_sidecars=tuple(
                    drifted_sidecar if sidecar == fixture.child.provider_contract else sidecar
                    for sidecar in runtime.provider_contract_sidecars
                ),
                plugin_results=tuple(
                    replace(
                        result,
                        provider_contract_sidecars=tuple(
                            drifted_sidecar
                            if sidecar == fixture.child.provider_contract
                            else sidecar
                            for sidecar in result.provider_contract_sidecars
                        ),
                    )
                    if result.plugin_id == fixture.child.provider.provider_plugin_id
                    else result
                    for result in runtime.plugin_results
                ),
            )
            drift_active = False

            def load_current(**_kwargs):
                return drifted if drift_active else runtime

            def checkpoint() -> None:
                nonlocal drift_active
                drift_active = True
                object.__setattr__(
                    runtime, "provider_contract_sidecars", drifted.provider_contract_sidecars
                )
                object.__setattr__(runtime, "plugin_results", drifted.plugin_results)

            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                side_effect=load_current,
            ):
                result = _invoke(fixture, checkpoint=checkpoint)

            self.assertEqual(result.invocation_state, "authority_denied")
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                _model_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )

    def test_provider_exception_is_outcome_unknown_with_closed_terminal_fact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )

            def raises(_request):
                raise RuntimeError("provider diagnostic must stay private")

            drifted = _runtime_with_model_handler(runtime, raises)
            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                return_value=drifted,
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.invocation_reason, _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON)
            events = _model_events(fixture)
            self.assertEqual(events[-1].payload["terminal_reason"], MODEL_PROVIDER_FAILED_REASON)
            self.assertNotIn("provider diagnostic", str(events[-1].payload))

    def test_escaped_provider_coroutine_is_closed_without_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )

            async def escaped(_request):
                return {"private": "prompt-bearing coroutine frame"}

            with (
                warnings.catch_warnings(record=True) as caught,
                patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    return_value=_runtime_with_model_handler(runtime, escaped),
                ),
            ):
                warnings.simplefilter("always", RuntimeWarning)
                result = _invoke(fixture)
                gc.collect()

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertFalse(
                tuple(warning for warning in caught if issubclass(warning.category, RuntimeWarning))
            )
            self.assertNotIn(
                b"prompt-bearing coroutine frame",
                database_path(fixture.app_home).read_bytes(),
            )

    def test_custom_awaitable_cleanup_hook_is_not_invoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )

            class CustomAwaitable:
                def __init__(self) -> None:
                    self.close_called = False

                def __await__(self):
                    if False:
                        yield None
                    return {"private": "custom awaitable frame"}

                async def close(self) -> None:
                    self.close_called = True

            escaped = CustomAwaitable()

            with (
                warnings.catch_warnings(record=True) as caught,
                patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    return_value=_runtime_with_model_handler(
                        runtime,
                        lambda _request: escaped,
                    ),
                ),
            ):
                warnings.simplefilter("always", RuntimeWarning)
                result = _invoke(fixture)
                gc.collect()

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertFalse(escaped.close_called)
            self.assertFalse(
                tuple(warning for warning in caught if issubclass(warning.category, RuntimeWarning))
            )
            self.assertNotIn(
                b"custom awaitable frame",
                database_path(fixture.app_home).read_bytes(),
            )

    def test_noncanonical_inference_contract_sidecar_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            mutations = (
                {"steward_plugin_id": "ai.branespace.untrusted.models"},
                {"contract_id": "model.infer.unsealed.v1"},
                {"contract_digest": "sha256:" + ("8" * 64)},
            )
            for mutation in mutations:
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    replace(
                        fixture.child,
                        provider_contract=replace(
                            fixture.child.provider_contract,
                            **mutation,
                        ),
                    )

    def test_malformed_provider_response_is_response_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )

            def malformed(_request):
                return {"schema_version": 1, "output": "private malformed value"}

            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                return_value=_runtime_with_model_handler(runtime, malformed),
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            self.assertEqual(
                _model_event_types(fixture),
                (
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                ),
            )
            self.assertNotIn(
                b"private malformed value", database_path(fixture.app_home).read_bytes()
            )

    def test_mismatched_provider_trace_is_response_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )

            def mismatched_trace(_request):
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "private decision"}],
                    "provider_trace": {
                        "provider_id": "ai.branespace.unsealed.provider",
                        "provider_plugin_id": MODEL_PROVIDER_PLUGIN_ID,
                        "request_schema": "model.infer.request.v1",
                        "response_schema": "model.infer.response.v1",
                    },
                }

            with patch.object(
                bound_invocations,
                "load_plugin_runtime_providers",
                return_value=_runtime_with_model_handler(runtime, mismatched_trace),
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "response_invalid")
            self.assertIsNone(result.response)
            self.assertNotIn(b"private decision", database_path(fixture.app_home).read_bytes())

    def test_typed_sink_rejects_parent_origin_mismatch_before_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            current = bound_invocations._inspect_current_inference_child(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                child=fixture.child,
            )
            request = bound_invocations._host_authored_request(
                child=fixture.child,
                text_inputs=("must not reach provider",),
                max_output_tokens=None,
            )
            prepared = bound_invocations._prepared_child_invocation(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime=current.runtime,
                child=fixture.child,
                request=request,
                command_origin="internal.fixture.bound_parent",
                vault=None,
            )

            result = bound_invocations._invoke_typed_model_inference_provider(
                prepared,
                expected_command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                expected_authority_scope=fixture.child.authority_scope,
            )

            self.assertEqual(result.invocation_state, "unavailable")
            self.assertIsNone(result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_started_fact_readback_uncertainty_is_explicit_after_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            current = bound_invocations._inspect_current_inference_child(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                child=fixture.child,
            )
            request = bound_invocations._host_authored_request(
                child=fixture.child,
                text_inputs=("readback probe",),
                max_output_tokens=None,
            )
            prepared = bound_invocations._prepared_child_invocation(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime=current.runtime,
                child=fixture.child,
                request=request,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=None,
            )
            context = bound_invocations._event_context(
                request_envelope=prepared.request_envelope,
                child=fixture.child,
            )
            original_get_event = (
                bound_invocations.model_invocation_events.SQLiteEventStore.get_event
            )
            read_count = 0

            def fail_second_read(store, event_id):
                nonlocal read_count
                read_count += 1
                if read_count == 1:
                    return original_get_event(store, event_id)
                raise RuntimeError("readback unavailable")

            with (
                patch.object(
                    bound_invocations.model_invocation_events.SQLiteEventStore,
                    "get_event",
                    new=fail_second_read,
                ),
                self.assertRaises(TransactionOutcomeUnknownError),
            ):
                bound_invocations.model_invocation_events.record_model_invocation_started_event(
                    app_home=fixture.app_home,
                    context=context,
                )

            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                _model_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )

    def test_started_fact_failures_prevent_provider_and_terminal_uncertainty_suppresses_response(
        self,
    ) -> None:
        cases = (
            ("started_failed", RuntimeError("started failed"), "unavailable", 0),
            (
                "started_unknown",
                TransactionOutcomeUnknownError("started uncertain"),
                "outcome_unknown",
                0,
            ),
            ("terminal_failed", RuntimeError("terminal failed"), "unavailable", 1),
            (
                "terminal_unknown",
                TransactionOutcomeUnknownError("terminal uncertain"),
                "outcome_unknown",
                1,
            ),
        )
        for name, failure, expected_state, expected_calls in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))
                target = (
                    "record_model_invocation_started_event"
                    if name.startswith("started")
                    else "record_model_invocation_terminal_event"
                )
                with patch.object(
                    bound_invocations.model_invocation_events,
                    target,
                    side_effect=failure,
                ):
                    result = _invoke(fixture)

                self.assertEqual(result.invocation_state, expected_state)
                self.assertIsNone(result.response)
                self.assertEqual(fixture.provider_call_count, expected_calls)

    def test_generic_trace_failure_does_not_suppress_confirmed_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with patch.object(
                bound_invocations,
                "trace_capability_provider_invocation_result",
                side_effect=RuntimeError("trace unavailable"),
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIsNotNone(result.response)
            self.assertEqual(fixture.provider_call_count, 1)

    def test_base_exception_from_outer_checkpoint_propagates_after_started_fact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            fatal = _FatalProbe("fatal outer checkpoint")

            with self.assertRaises(_FatalProbe) as raised:
                _invoke(
                    fixture,
                    checkpoint=lambda: (_ for _ in ()).throw(fatal),
                )

            self.assertIs(raised.exception, fatal)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                _model_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )

    def test_base_exception_from_provider_propagates_with_started_only_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = bound_invocations.load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )
            fatal = _FatalProbe("fatal provider control flow")
            entered = False

            def raises(_request):
                nonlocal entered
                entered = True
                raise fatal

            with (
                patch.object(
                    bound_invocations,
                    "load_plugin_runtime_providers",
                    return_value=_runtime_with_model_handler(runtime, raises),
                ),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _invoke(fixture)

            self.assertIs(raised.exception, fatal)
            self.assertTrue(entered)
            self.assertEqual(
                _model_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )

    def test_unexpected_typed_sink_exception_is_conservatively_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            with patch.object(
                bound_invocations,
                "_invoke_typed_model_inference_provider",
                side_effect=RuntimeError("sink boundary failed"),
            ):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response)
            self.assertEqual(
                _model_event_types(fixture),
                (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
            )


def _build_fixture(root: Path, *, grant: bool = True) -> _Fixture:
    fixture, call_log = _build_dependency_fixture(root)
    dependency = _retention_dependency(fixture)
    child = _PresealedModelInferenceChild(
        caller_activation=dependency.caller_activation,
        provider=dependency.provider,
        provider_activation=dependency.provider_activation,
        provider_contract=dependency.provider_contract,
        authority_scope=dependency.authority_scope,
        binding_context=dependency.binding_context,
    )
    result = _Fixture(
        app_home=fixture.app_home,
        source_root=fixture.source_root,
        call_log=call_log,
        child=child,
    )
    if grant:
        _grant(result)
    return result


def _grant(fixture: _Fixture) -> None:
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


def _revoke(fixture: _Fixture) -> None:
    revoke_model_inference_authority(
        home=fixture.app_home,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
    )


def _invoke(
    fixture: _Fixture,
    *,
    text_inputs: tuple[str, ...] = ("decide whether to retain",),
    max_output_tokens: int | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    checkpoint=lambda: None,
) -> _BoundModelInferenceInvocationResult:
    return _invoke_presealed_model_inference(
        app_home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        child=fixture.child,
        text_inputs=text_inputs,
        max_output_tokens=max_output_tokens,
        command_origin=command_origin,
        vault=None,
        pre_provider_revalidation=checkpoint,
    )


def _model_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            MODEL_INVOCATION_FAILED_EVENT_TYPE,
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        ),
    )


def _model_event_types(fixture: _Fixture) -> tuple[str, ...]:
    return tuple(event.event_type for event in _model_events(fixture))


def _runtime_with_model_handler(runtime, handler):
    replacement = ProviderHandlerReference(
        provider_id=MODEL_INFER_PROVIDER_ID,
        provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        capability_name="model.infer",
        handler=handler,
    )
    return replace(
        runtime,
        provider_handlers=tuple(
            replacement if candidate.provider_id == MODEL_INFER_PROVIDER_ID else candidate
            for candidate in runtime.provider_handlers
        ),
    )


def _runtime_with_model_contract_sidecars(runtime, *, sidecars):
    def replace_sidecars(existing):
        return (
            *(
                candidate
                for candidate in existing
                if (
                    candidate.provider_id,
                    candidate.provider_plugin_id,
                    candidate.capability_name,
                )
                != (
                    MODEL_INFER_PROVIDER_ID,
                    MODEL_PROVIDER_PLUGIN_ID,
                    "model.infer",
                )
            ),
            *sidecars,
        )

    return replace(
        runtime,
        provider_contract_sidecars=replace_sidecars(runtime.provider_contract_sidecars),
        plugin_results=tuple(
            replace(
                result,
                provider_contract_sidecars=replace_sidecars(result.provider_contract_sidecars),
            )
            if result.plugin_id == MODEL_PROVIDER_PLUGIN_ID
            else result
            for result in runtime.plugin_results
        ),
    )


if __name__ == "__main__":
    unittest.main()
