from __future__ import annotations

import gc
import tempfile
import unittest
import warnings
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.models.inference import bound_invocations
from branespace.app.services.models.inference.authority_commands import (
    revoke_model_inference_authority,
)
from branespace.app.services.models.inference.bound_invocations import (
    _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON,
    _BOUND_INFERENCE_REQUEST_INVALID_REASON,
    _BOUND_INFERENCE_UNAVAILABLE_REASON,
    _BoundModelInferenceInvocationResult,
    _invoke_presealed_model_inference,
    _PresealedModelInferenceChild,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    read_events_by_type,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
)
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


@contextmanager
def _temporary_fixture(*, grant: bool = True):
    with tempfile.TemporaryDirectory() as root:
        yield _build_fixture(Path(root), grant=grant)


@contextmanager
def _loaded_runtime(fixture: _Fixture):
    with bound_invocations.load_plugin_runtime_providers(
        home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
    ) as runtime:
        yield replace(runtime, _owned_storage=None)


@contextmanager
def _loaded_fixture():
    with _temporary_fixture() as fixture, _loaded_runtime(fixture) as runtime:
        yield fixture, runtime


def _patch_runtime_loader(runtime):
    return patch.object(bound_invocations, "load_plugin_runtime_providers", return_value=runtime)


class BoundModelInferenceInvocationTests(unittest.TestCase):
    def test_missing_publication_is_unavailable_and_child_identity_stays_exact(self):
        with _loaded_fixture() as (fixture, runtime), ExitStack() as owners:
            with _patch_runtime_loader(replace(runtime, _publication_metadata=None)) as load:
                self.assertEqual(_invoke(fixture).invocation_state, "unavailable")
            self.assertEqual(load.call_count, 1)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(_model_event_types(fixture), ())
            arguments = dict(app_home=fixture.app_home, plugin_source_roots=(fixture.source_root,))
            previous = bound_invocations._inspect_current_inference_child(
                **arguments,
                child=fixture.child,
                _own_runtime=owners.enter_context,
            )
            copied = bound_invocations._inspect_current_inference_child(
                **arguments,
                child=replace(fixture.child),
                _previous=previous,
                _own_runtime=owners.enter_context,
            )
            self.assertEqual(copied.state, "unavailable")

    def test_invalid_request_or_origin_never_starts_or_invokes(self) -> None:
        with _temporary_fixture() as fixture:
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
            with self.subTest(case=case), _temporary_fixture() as fixture:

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
            with self.subTest(case=case), _temporary_fixture() as fixture:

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

    def test_runtime_drift_during_outer_checkpoint_is_caught_before_egress(self) -> None:
        with _loaded_fixture() as (fixture, runtime):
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
        with _loaded_fixture() as (fixture, runtime):

            def raises(_request):
                raise RuntimeError("provider diagnostic must stay private")

            drifted = _runtime_with_model_handler(runtime, raises)
            with _patch_runtime_loader(drifted):
                result = _invoke(fixture)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.invocation_reason, _BOUND_INFERENCE_OUTCOME_UNKNOWN_REASON)
            events = _model_events(fixture)
            self.assertEqual(events[-1].payload["terminal_reason"], MODEL_PROVIDER_FAILED_REASON)
            self.assertNotIn("provider diagnostic", str(events[-1].payload))

    def test_escaped_provider_coroutine_is_closed_without_warning(self) -> None:
        with _loaded_fixture() as (fixture, runtime):

            async def escaped(_request):
                return {"private": "prompt-bearing coroutine frame"}

            with (
                warnings.catch_warnings(record=True) as caught,
                _patch_runtime_loader(_runtime_with_model_handler(runtime, escaped)),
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

    def test_typed_sink_rejects_parent_origin_mismatch_before_handler(self) -> None:
        with _temporary_fixture() as fixture, ExitStack() as owners:
            current = bound_invocations._inspect_current_inference_child(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                child=fixture.child,
                _own_runtime=owners.enter_context,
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

    def test_base_exception_from_outer_checkpoint_propagates_after_started_fact(self) -> None:
        with _temporary_fixture() as fixture:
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


def _build_fixture(root: Path, *, grant: bool = True) -> _Fixture:
    fixture, call_log = _build_dependency_fixture(root)
    with fixture.runtime:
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
    with select_core_storage(fixture.app_home) as selected:
        revoke_model_inference_authority(
            storage_provider=selected.conversation_storage(),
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
