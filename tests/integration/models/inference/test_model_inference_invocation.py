from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.capabilities.admissions import (
    queries as capability_admission_queries,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as capability_invocation_queries,
)
from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.models.inference import (
    ModelInferenceDownstreamProviderRequirementDeclaration,
    invoke_model_inference_with_trace,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.models.inference import commands as model_inference_commands
from branespace.app.services.models.inference import (
    delegation_runtime as model_inference_delegation_runtime,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import (
    SQLiteRelationStore,
    read_relations_for_target,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.branes import (
    RelationTargetType,
)
from tests.support.models.inference_invocations import (
    invoke_context_handler_for_scope_test,
    write_many_model_provider_fixture,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    grant_model_infer,
    grant_scoped_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_model_binding_uses_complete_registry_beyond_diagnostic_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            provider_ids = write_many_model_provider_fixture(
                plugin_source_root,
                provider_count=51,
            )
            selected_provider_id = provider_ids[-1]
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                MODEL_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_scoped_model_infer(
                app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                provider_id=selected_provider_id,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            )
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("provider beyond diagnostics"),
                provider_id=selected_provider_id,
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            assert prepared.preparation.preflight is not None
            self.assertEqual(prepared.preparation.preflight.provider_count, 51)
            self.assertEqual(len(prepared.preparation.preflight.providers), 50)
            self.assertNotIn(
                selected_provider_id,
                tuple(
                    provider.provider_id for provider in prepared.preparation.preflight.providers
                ),
            )
            assert prepared.operation_binding_context is not None
            self.assertEqual(
                prepared.operation_binding_context.primary.provider_id,
                selected_provider_id,
            )

    def test_prepared_model_invocation_loads_and_retains_one_default_runtime_generation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            actual_loader = capability_admission_queries.load_plugin_runtime_providers
            load_count = 0

            def load_once(*args, **kwargs):
                nonlocal load_count
                load_count += 1
                return actual_loader(*args, **kwargs)

            with (
                patch.object(
                    capability_admission_queries,
                    "load_plugin_runtime_providers",
                    side_effect=load_once,
                ),
                patch.object(
                    model_inference_commands,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("model inference reloaded the runtime"),
                ),
                patch.object(
                    capability_invocation_queries,
                    "load_plugin_runtime_providers",
                    side_effect=AssertionError("provider invocation reloaded the runtime"),
                ),
            ):
                prepared = prepare_model_inference_provider_invocation(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("one default generation"),
                    provider_id=MODEL_PROVIDER_ID,
                    plugin_source_roots=(plugin_source_root,),
                )
                result = invoke_prepared_model_inference_provider(prepared)
            self.assertEqual(load_count, 1)
            self.assertIsNotNone(prepared.runtime_loading_result)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_prepared_model_invocation_uses_one_supplied_runtime_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            runtime_generation = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("one runtime generation"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
                runtime_loading_result=runtime_generation,
            )
            with patch.object(
                model_inference_commands,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("model invocation reloaded the runtime"),
            ):
                result = invoke_prepared_model_inference_provider(prepared)
            self.assertIs(prepared.runtime_loading_result, runtime_generation)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_denies_high_risk_model_infer_before_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertFalse(call_log_path.exists())

    def test_invalid_model_infer_payload_without_grant_uses_scoped_authority_denial(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
                "model": {"requested_model_id": "deterministic.echo"},
            }
            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertNotEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(
                invocation.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertEqual(traced.trace_state, "recorded")
            self.assertFalse(call_log_path.exists())

    def test_valid_model_infer_request_invokes_provider_and_records_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertIsNotNone(invocation.response_envelope)
            assert invocation.response_envelope is not None
            self.assertEqual(
                invocation.response_envelope.data["output"][0]["text"],
                "deterministic: hello model",
            )
            self.assertEqual(
                invocation.response_envelope.data["provider_trace"],
                {
                    "provider_id": MODEL_PROVIDER_ID,
                    "provider_plugin_id": MODEL_PROVIDER_PLUGIN_ID,
                    "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
                    "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
                },
            )
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )
            self.assertEqual(traces.database_error, None)
            self.assertEqual(traces.invalid_trace_count, 0)
            trace = traces.traces[-1]
            self.assertEqual(trace.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

    def test_caller_cannot_inject_downstream_requirement_topology(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                MODEL_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("caller topology injection"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "not_routed")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "caller-supplied downstream requirement declarations are not authoritative.",
            )
            self.assertFalse(call_log_path.exists())

    def test_context_aware_model_provider_receives_host_binding_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            call_log_text = call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            (
                "binding-context: ready; downstream_required=True; "
                "binding_count=2; "
                f"primary={MODEL_PROVIDER_ID}; downstream={DOWNSTREAM_MODEL_PROVIDER_ID}"
            ),
        )
        self.assertEqual(call_log_text, "called\n")
        self.assertTrue(downstream_call_log_exists)

    def test_context_aware_provider_invokes_bound_downstream_model_inference(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            runtime_generation = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            runtime_arguments = []
            actual_invoke_model_inference = model_inference_commands.invoke_model_inference

            provider = runtime_generation._publication_metadata.storage_provider
            phase_session = type(provider).phase_session
            cuts = []

            @contextmanager
            def counted(owner, **kwargs):
                self.assertIs(owner, provider)
                cuts.append(kwargs.get("readonly", False))
                with phase_session(owner, **kwargs) as session:
                    yield session

            with (
                patch.object(type(provider), "phase_session", counted),
                patch.object(
                    type(provider), "session", side_effect=AssertionError("helper session")
                ),
            ):
                prepared = prepare_model_inference_provider_invocation(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("delegated hello"),
                    provider_id=MODEL_PROVIDER_ID,
                    downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    plugin_source_roots=(plugin_source_root,),
                    runtime_loading_result=runtime_generation,
                    storage_provider=provider,
                )
                self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertEqual(cuts, [True])

            def invoke_with_runtime_capture(**kwargs):
                runtime_arguments.append(kwargs.get("runtime_loading_result"))
                return actual_invoke_model_inference(**kwargs)

            with patch.object(
                model_inference_commands,
                "invoke_model_inference",
                side_effect=invoke_with_runtime_capture,
            ):
                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("delegated hello"),
                    provider_id=MODEL_PROVIDER_ID,
                    downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    plugin_source_roots=(plugin_source_root,),
                    runtime_loading_result=runtime_generation,
                )
            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).traces
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            ("delegated: deterministic: delegated hello; state=succeeded; trace=recorded"),
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")
        self.assertEqual(len(runtime_arguments), 2)
        self.assertTrue(all(item is runtime_generation for item in runtime_arguments))
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(
            [(trace.caller_plugin_id, trace.selected_provider_id) for trace in traces[-2:]],
            [
                (MODEL_PROVIDER_PLUGIN_ID, DOWNSTREAM_MODEL_PROVIDER_ID),
                (MODEL_CALLER_PLUGIN_ID, MODEL_PROVIDER_ID),
            ],
        )
        for trace in traces[-2:]:
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

    def test_bound_model_invoker_is_revoked_after_context_handler_returns(self) -> None:
        callback_payloads = []
        callback_result = object()
        retained = {}

        def invoke_bound(payload):
            callback_payloads.append(payload)
            return callback_result

        def handler(_request, context):
            retained["context"] = context
            retained["bound_method"] = context.invoke_bound_model_inference
            retained["private_invoker"] = context._bound_model_inference_invoker
            retained["in_handler_result"] = context.invoke_bound_model_inference(
                {"scope": "in-handler"}
            )
            return {"status": "handled"}

        with tempfile.TemporaryDirectory() as tmpdir:
            result = invoke_context_handler_for_scope_test(
                app_home=Path(tmpdir),
                handler=handler,
                bound_model_inference_invoker=invoke_bound,
            )

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIs(retained["in_handler_result"], callback_result)
        self.assertEqual(callback_payloads, [{"scope": "in-handler"}])
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained["context"].invoke_bound_model_inference({"scope": "retained-context"})
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained["bound_method"]({"scope": "retained-method"})
        self.assertFalse(hasattr(retained["private_invoker"], "_callback"))
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained["private_invoker"]({"scope": "retained-private-wrapper"})
        self.assertEqual(callback_payloads, [{"scope": "in-handler"}])

    def test_bound_model_invoker_is_revoked_after_context_handler_raises(self) -> None:
        callback_payloads = []
        retained = {}

        def invoke_bound(payload):
            callback_payloads.append(payload)
            return object()

        def handler(_request, context):
            retained["context"] = context
            retained["bound_method"] = context.invoke_bound_model_inference
            context.invoke_bound_model_inference({"scope": "in-handler"})
            raise RuntimeError("provider failure")

        with tempfile.TemporaryDirectory() as tmpdir:
            result = invoke_context_handler_for_scope_test(
                app_home=Path(tmpdir),
                handler=handler,
                bound_model_inference_invoker=invoke_bound,
            )

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(callback_payloads, [{"scope": "in-handler"}])
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained["context"].invoke_bound_model_inference({"scope": "retained-context"})
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained["bound_method"]({"scope": "retained-method"})
        self.assertEqual(callback_payloads, [{"scope": "in-handler"}])

    def test_bound_model_invoker_sanitizes_host_callback_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_to_bound_model=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("adversarial child"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            invoker = model_inference_commands.bound_model_inference_invoker_from_prepared(prepared)
            assert invoker is not None

            with patch.object(
                model_inference_commands,
                "invoke_model_inference_with_trace",
                side_effect=RuntimeError(
                    "host traceback leaked /private/branespace.db secret-token-123"
                ),
            ):
                result = invoker(model_request("adversarial child"))
            with patch.object(
                model_inference_commands,
                "invoke_model_inference_with_trace",
                side_effect=KeyboardInterrupt,
            ) as forbidden_reinvocation:
                second_result = invoker(model_request("second call must fail closed"))
            forbidden_reinvocation.assert_not_called()
            self.assertEqual(second_result.invocation_state, "unavailable")

        self.assertEqual(
            asdict(result),
            {
                "invocation_state": "unavailable",
                "invocation_reason": "bound model inference unavailable.",
                "response_envelope": None,
                "provider_error_type": None,
                "provider_error_reason": None,
                "response_error": None,
                "trace_state": "failed",
                "trace_reason": "bound model inference unavailable.",
                "trace_event_id": None,
                "trace_event_sequence": None,
            },
        )
        result_repr = repr(result)
        self.assertNotIn("host traceback leaked", result_repr)
        self.assertNotIn("private/branespace", result_repr)
        self.assertNotIn("secret-token-123", result_repr)
        self.assertFalse(downstream_call_log_path.exists())

    def test_delegation_persistence_failures_do_not_reinvoke_providers(self) -> None:
        for failure_kind in ("intent", "trace", "relation"):
            with self.subTest(failure_kind=failure_kind), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = initialized_home(root)
                plugin_source_root = root / "plugins"
                primary_call_log_path = root / "primary-model-provider-calls.log"
                downstream_call_log_path = root / "downstream-model-provider-calls.log"
                write_model_provider_fixture(
                    plugin_source_root,
                    call_log_path=primary_call_log_path,
                    delegate_to_bound_model=True,
                    requires_model_infer=True,
                    declares_model_authority=True,
                )
                write_model_provider_fixture(
                    plugin_source_root,
                    plugin_dir_name="downstream_model_provider",
                    plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    call_log_path=downstream_call_log_path,
                )
                write_model_caller_fixture(plugin_source_root)
                install_enable_activate_plugin(
                    app_home,
                    MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    MODEL_CALLER_PLUGIN_ID,
                    plugin_source_root,
                )
                grant_model_infer(app_home)
                grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

                if failure_kind == "intent":
                    persistence_failure = patch.object(
                        model_inference_delegation_runtime,
                        "record_delegation_intent_event",
                        side_effect=RuntimeError("intent persistence unavailable"),
                    )
                elif failure_kind == "trace":
                    persistence_failure = patch(
                        "branespace.app.services.governance.capabilities.invocation_traces.commands."
                        "record_trace_event",
                        side_effect=RuntimeError("trace persistence unavailable"),
                    )
                else:
                    persistence_failure = patch.object(
                        SQLiteRelationStore,
                        "find_relation_by_type_and_participants",
                        side_effect=RuntimeError("relation persistence unavailable"),
                    )
                with persistence_failure as failed_persistence:
                    traced = invoke_model_inference_with_trace(
                        home=app_home,
                        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        payload=model_request(f"{failure_kind} persistence failure"),
                        provider_id=MODEL_PROVIDER_ID,
                        downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                        plugin_source_roots=(plugin_source_root,),
                    )

                self.assertEqual(
                    traced.invocation_result.invocation_state,
                    "provider_failed",
                )
                self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
                if failure_kind == "intent":
                    self.assertFalse(downstream_call_log_path.exists())
                else:
                    self.assertEqual(
                        downstream_call_log_path.read_text(encoding="utf-8"),
                        "called\n",
                    )
                self.assertGreater(failed_persistence.call_count, 0)

    def test_composite_provider_must_invoke_bound_model_exactly_once(self) -> None:
        cases = (
            ("zero_calls", {"skip_bound_model": True}, False),
            ("two_calls", {"delegate_twice": True}, True),
        )
        for name, primary_options, downstream_called in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = initialized_home(root)
                plugin_source_root = root / "plugins"
                primary_call_log_path = root / "primary-model-provider-calls.log"
                downstream_call_log_path = root / "downstream-model-provider-calls.log"
                write_model_provider_fixture(
                    plugin_source_root,
                    call_log_path=primary_call_log_path,
                    requires_model_infer=True,
                    **primary_options,
                )
                write_model_provider_fixture(
                    plugin_source_root,
                    plugin_dir_name="downstream_model_provider",
                    plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    call_log_path=downstream_call_log_path,
                )
                write_model_caller_fixture(plugin_source_root)
                install_enable_activate_plugin(
                    app_home,
                    MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                install_enable_activate_plugin(
                    app_home,
                    MODEL_CALLER_PLUGIN_ID,
                    plugin_source_root,
                )
                grant_model_infer(app_home)
                grant_model_infer(
                    app_home,
                    caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                )

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request(name),
                    provider_id=MODEL_PROVIDER_ID,
                    downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    plugin_source_roots=(plugin_source_root,),
                )
                request = traced.invocation_result.request_envelope
                assert request is not None
                terminal = read_model_invocation_terminal_event_after(
                    storage_provider=sqlite_storage_provider(app_home),
                    invocation_id=request.invocation_id,
                    after_sequence=0,
                )
                assert terminal is not None
                relations = read_relations_for_target(
                    database_path(app_home),
                    target_type=RelationTargetType.EVENT.value,
                    target_id=terminal.event_id,
                    limit=10,
                )
                primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
                downstream_call_log_exists = downstream_call_log_path.exists()

            self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(primary_call_log_text, "called\n")
            self.assertEqual(downstream_call_log_exists, downstream_called)
            self.assertFalse(
                any(
                    relation.relation_type == DELEGATED_MODEL_INFERENCE_RELATION_TYPE
                    for relation in relations
                )
            )


if __name__ == "__main__":
    unittest.main()
