from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.capability_invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.capability_invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.capability_invocations.queries import invoke_provider_handler
from branespace.app.services.model_inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    invoke_model_inference_with_trace,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.model_inference import commands as model_inference_commands
from branespace.app.services.model_inference.invocation_event_queries import (
    inspect_model_invocation_delegated_model_inference_links,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.plugin_runtime import ProviderHandlerReference
from branespace.app.services.plugins.commands import disable_plugin
from branespace.app.services.runtime_connection_context import RuntimeConnectionResolutionError
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.relations.store import read_relations_for_target
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.capability_invocations import CapabilityInvocationRequestEnvelope
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_provider"
MODEL_PROVIDER_ID = "ai.branespace.fixture.model_provider.default"
DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.downstream_model_provider"
DOWNSTREAM_MODEL_PROVIDER_ID = "ai.branespace.fixture.downstream_model_provider.default"
MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.model_caller"
DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"
FIXTURE_MODEL_PROVIDER_CLASS = "cloud_api"
FIXTURE_MODEL_DATA_EGRESS_CLASS = "external_provider"
FIXTURE_MODEL_CONNECTION_TYPE_ID = "ai.branespace.fixture.model_connection"


def model_request(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "generation": {
            "max_output_tokens": 64,
        },
        "model": {
            "requested_model_id": "deterministic.echo",
        },
        "metadata": {},
    }


class ModelInferenceInvocationTests(unittest.TestCase):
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

    def test_invalid_model_infer_payload_without_grant_keeps_generic_admission_denial(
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
                "risk class high requires an explicit grant.",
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

            traces = list_capability_invocation_traces(home=app_home)
            self.assertEqual(traces.database_error, None)
            self.assertEqual(traces.invalid_trace_count, 0)
            trace = traces.traces[-1]
            self.assertEqual(trace.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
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
        self.assertFalse(downstream_call_log_exists)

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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated hello"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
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
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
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
            with (
                patch.object(
                    model_inference_commands,
                    "invoke_model_inference_with_trace",
                    side_effect=KeyboardInterrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                invoker(model_request("process control must propagate"))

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
        for failure_kind in ("trace", "relation"):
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
                grant_scoped_model_infer(
                    app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    provider_id=MODEL_PROVIDER_ID,
                    provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                )
                grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

                if failure_kind == "trace":
                    persistence_failure = patch(
                        "branespace.app.services.capability_invocation_traces.commands."
                        "record_trace_event",
                        side_effect=RuntimeError("trace persistence unavailable"),
                    )
                else:
                    persistence_failure = patch.object(
                        model_inference_commands.SQLiteRelationStore,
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
                        downstream_requirement_declarations=(
                            ModelInferenceDownstreamProviderRequirementDeclaration(
                                primary_provider_id=MODEL_PROVIDER_ID,
                            ),
                        ),
                        plugin_source_roots=(plugin_source_root,),
                    )

                self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
                self.assertEqual(primary_call_log_path.read_text(encoding="utf-8"), "called\n")
                self.assertEqual(
                    downstream_call_log_path.read_text(encoding="utf-8"),
                    "called\n",
                )
                self.assertGreater(failed_persistence.call_count, 0)

    def test_bound_model_delegation_records_parent_child_trace_relation(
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
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_scoped_model_infer(
                app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            )
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated relation"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
            parent_request = traced.invocation_result.request_envelope
            assert parent_request is not None
            parent_terminal = read_model_invocation_terminal_event_after(
                database_path(app_home),
                invocation_id=parent_request.invocation_id,
                after_sequence=0,
            )
            assert parent_terminal is not None
            relations = read_relations_for_target(
                database_path(app_home),
                target_type=RelationTargetType.EVENT.value,
                target_id=parent_terminal.event_id,
                limit=10,
            )

        child_trace = traces[-2]
        delegation_relations = [
            relation
            for relation in relations
            if relation.relation_type == DELEGATED_MODEL_INFERENCE_RELATION_TYPE
        ]
        self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
        self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(len(delegation_relations), 1)
        self.assertEqual(
            delegation_relations[0].participants,
            (
                RelationParticipant(
                    role="parent_model_invocation_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=parent_terminal.event_id,
                    position=1,
                ),
                RelationParticipant(
                    role="child_model_inference_trace_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=child_trace.event_id,
                    position=2,
                ),
            ),
        )

    def test_bound_model_delegation_records_relation_for_denied_child_trace(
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
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_scoped_model_infer(
                app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated denied relation"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
            parent_request = traced.invocation_result.request_envelope
            assert parent_request is not None
            parent_terminal = read_model_invocation_terminal_event_after(
                database_path(app_home),
                invocation_id=parent_request.invocation_id,
                after_sequence=0,
            )
            assert parent_terminal is not None
            relations = read_relations_for_target(
                database_path(app_home),
                target_type=RelationTargetType.EVENT.value,
                target_id=parent_terminal.event_id,
                limit=10,
            )
            inspected = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                model_invocation_event_id=parent_terminal.event_id,
            )
            downstream_call_log_exists = downstream_call_log_path.exists()

        child_trace = traces[-2]
        delegation_relations = [
            relation
            for relation in relations
            if relation.relation_type == DELEGATED_MODEL_INFERENCE_RELATION_TYPE
        ]
        self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
        self.assertEqual(child_trace.invocation_state, "admission_denied")
        self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertFalse(downstream_call_log_exists)
        self.assertEqual(len(delegation_relations), 1)
        self.assertEqual(inspected.relation_count, 1)
        self.assertIsNone(inspected.relations[0].relation_error)
        self.assertIsNone(inspected.relations[0].child_trace_event.invocation_id)
        self.assertEqual(
            delegation_relations[0].participants,
            (
                RelationParticipant(
                    role="parent_model_invocation_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=parent_terminal.event_id,
                    position=1,
                ),
                RelationParticipant(
                    role="child_model_inference_trace_event",
                    target_type=RelationTargetType.EVENT,
                    target_id=child_trace.event_id,
                    position=2,
                ),
            ),
        )

    def test_bound_model_delegation_records_relation_for_failed_child_traces(
        self,
    ) -> None:
        cases = (
            {
                "name": "provider_failed",
                "expected_state": "provider_failed",
                "downstream_options": {
                    "delegate_to_bound_model": True,
                    "requires_model_infer": True,
                },
            },
            {
                "name": "response_invalid",
                "expected_state": "response_invalid",
                "downstream_options": {
                    "invalid_response": True,
                },
            },
        )
        for case in cases:
            with self.subTest(name=case["name"]), tempfile.TemporaryDirectory() as tmpdir:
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
                    **case["downstream_options"],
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
                grant_scoped_model_infer(
                    app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    provider_id=MODEL_PROVIDER_ID,
                    provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                )
                grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request(f"delegated {case['name']} relation"),
                    provider_id=MODEL_PROVIDER_ID,
                    downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                    downstream_requirement_declarations=(
                        ModelInferenceDownstreamProviderRequirementDeclaration(
                            primary_provider_id=MODEL_PROVIDER_ID,
                        ),
                    ),
                    plugin_source_roots=(plugin_source_root,),
                )
                traces = list_capability_invocation_traces(home=app_home).traces
                parent_request = traced.invocation_result.request_envelope
                assert parent_request is not None
                parent_terminal = read_model_invocation_terminal_event_after(
                    database_path(app_home),
                    invocation_id=parent_request.invocation_id,
                    after_sequence=0,
                )
                assert parent_terminal is not None
                relations = read_relations_for_target(
                    database_path(app_home),
                    target_type=RelationTargetType.EVENT.value,
                    target_id=parent_terminal.event_id,
                    limit=10,
                )

            child_trace = traces[-2]
            delegation_relations = [
                relation
                for relation in relations
                if relation.relation_type == DELEGATED_MODEL_INFERENCE_RELATION_TYPE
            ]
            self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
            self.assertEqual(child_trace.invocation_state, case["expected_state"])
            self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
            self.assertEqual(len(delegation_relations), 1)
            self.assertEqual(
                delegation_relations[0].participants,
                (
                    RelationParticipant(
                        role="parent_model_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=parent_terminal.event_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="child_model_inference_trace_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=child_trace.event_id,
                        position=2,
                    ),
                ),
            )

    def test_bound_model_delegation_result_hides_host_internals(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            primary_call_log_path = root / "primary-model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=primary_call_log_path,
                delegate_inspect_result_surface=True,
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
                payload=model_request("delegated surface"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated surface: clean; state=succeeded; trace=recorded",
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")

    def test_bound_model_delegation_requires_downstream_binding(self) -> None:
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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("no downstream"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)

    def test_bound_model_delegation_rejects_provider_override_argument(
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
                delegate_with_provider_override=True,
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
                payload=model_request("override denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)

    def test_bound_model_delegation_checks_delegator_model_authority(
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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegator lacks grant"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            traces = list_capability_invocation_traces(home=app_home).traces
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_exists = downstream_call_log_path.exists()

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=admission_denied; trace=recorded",
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertFalse(downstream_call_log_exists)
        self.assertEqual(traces[-2].caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(traces[-2].selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(traces[-2].invocation_state, "admission_denied")

    def test_bound_model_delegation_rejects_nested_delegation(self) -> None:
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
                delegate_to_bound_model=True,
                requires_model_infer=True,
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
            grant_model_infer(
                app_home,
                caller_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("nested denied"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )
            primary_call_log_text = primary_call_log_path.read_text(encoding="utf-8")
            downstream_call_log_text = downstream_call_log_path.read_text(encoding="utf-8")

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data["output"][0]["text"],
            "delegated: state=provider_failed; trace=recorded",
        )
        self.assertEqual(primary_call_log_text, "called\n")
        self.assertEqual(downstream_call_log_text, "called\n")

    def test_prepared_model_invocation_revalidates_downstream_binding_context(
        self,
    ) -> None:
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            disable_plugin(
                home=app_home,
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_handlerless_downstream_binding(
        self,
    ) -> None:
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_downstream_binding_requires_context_aware_primary_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "selected provider handler cannot receive model inference binding context.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_legacy_primary_binding_context(
        self,
    ) -> None:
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_mismatched_binding_primary(
        self,
    ) -> None:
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
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            forged_primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                provider_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=False,
                    primary=forged_primary,
                    downstream=None,
                    bindings=(forged_primary,),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_self_recursive_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            downstream = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=True,
                    primary=primary,
                    downstream=downstream,
                    bindings=(primary, downstream),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())

    def test_explicit_undeclared_downstream_binding_fails_before_provider(
        self,
    ) -> None:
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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "downstream provider binding is not declared for primary provider.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_handlerless_downstream_binding_fails_before_provider(
        self,
    ) -> None:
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
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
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

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                downstream_requirement_declarations=(
                    ModelInferenceDownstreamProviderRequirementDeclaration(
                        primary_provider_id=MODEL_PROVIDER_ID,
                    ),
                ),
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "one or more model inference provider roles could not be bound.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_invalid_model_infer_payload_short_circuits_before_provider(self) -> None:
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
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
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
            self.assertEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(traced.trace_state, "skipped")
            self.assertIsNone(invocation.response_envelope)
            self.assertFalse(call_log_path.exists())
            self.assertNotIn("secret-token-123", invocation.invocation_reason)

    def test_invalid_model_infer_response_maps_to_response_invalid_without_secret_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                invalid_response=True,
            )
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
            self.assertEqual(invocation.invocation_state, "response_invalid")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assertIsNone(invocation.response_envelope)
            self.assertIsNotNone(invocation.response_error)
            self.assertNotIn("secret-token-123", invocation.invocation_reason)
            self.assertNotIn("secret-token-123", invocation.response_error or "")
            traces = list_capability_invocation_traces(home=app_home)
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "response_invalid")
            self.assertNotIn("secret-token-123", trace.response_error or "")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)


def invoke_context_handler_for_scope_test(
    *,
    app_home: Path,
    handler,
    bound_model_inference_invoker,
):
    request_envelope = CapabilityInvocationRequestEnvelope(
        invocation_id="scope-test-invocation",
        command_name="test model inference",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        requested_provider_id=MODEL_PROVIDER_ID,
        selected_provider_id=MODEL_PROVIDER_ID,
        selected_provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
        selected_risk_class=RiskClass.HIGH.value,
        payload={"scope": "parent"},
    )
    preparation = CapabilityInvocationEnvelopePreparationResult(
        app_home=app_home,
        command_name=request_envelope.command_name,
        command_origin=request_envelope.command_origin,
        command_allowed=True,
        command_reason="test command allowed",
        caller_plugin_id=request_envelope.caller_plugin_id,
        capability_name=request_envelope.capability_name,
        requested_provider_id=request_envelope.requested_provider_id,
        preparation_state="ready",
        preparation_reason="test invocation ready",
        payload_error=None,
        preflight=None,
        request_envelope=request_envelope,
    )
    return invoke_provider_handler(
        preparation=preparation,
        request_envelope=request_envelope,
        handler_ref=ProviderHandlerReference(
            provider_id=MODEL_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            handler=handler,
        ),
        plugin_source_roots=(),
        vault=None,
        bound_model_inference_invoker=bound_model_inference_invoker,
    )


def grant_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str = MODEL_CALLER_PLUGIN_ID,
) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def grant_scoped_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
    model_id: str = "deterministic.echo",
) -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=FIXTURE_MODEL_PROVIDER_CLASS,
        model_id=model_id,
        data_egress_class=FIXTURE_MODEL_DATA_EGRESS_CLASS,
        connection_type_id=FIXTURE_MODEL_CONNECTION_TYPE_ID,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


def write_model_provider_fixture(
    source_root: Path,
    *,
    plugin_dir_name: str = "model_provider",
    plugin_id: str = MODEL_PROVIDER_PLUGIN_ID,
    provider_id: str = MODEL_PROVIDER_ID,
    call_log_path: Path,
    invalid_response: bool = False,
    context_aware_binding_context: bool = False,
    delegate_to_bound_model: bool = False,
    delegate_inspect_result_surface: bool = False,
    delegate_with_provider_override: bool = False,
    handlerless: bool = False,
    requires_model_infer: bool = False,
    declares_model_authority: bool = False,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=([MODEL_INFER_CAPABILITY_NAME] if requires_model_infer else []),
    )
    if invalid_response:
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'secret-token-123'}],",
            "        'raw_secret': 'secret-token-123',",
            "    }",
        )
    else:
        response_lines = (
            "    input_text = ' '.join(block['text'] for block in request.payload['input'])",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': f'deterministic: {input_text}'}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if context_aware_binding_context:
        response_lines = (
            "    binding_context = context.operation_binding_context",
            "    downstream = binding_context.downstream",
            "    output_text = (",
            "        f'binding-context: {binding_context.state}; '",
            "        f'downstream_required={binding_context.downstream_required}; '",
            "        f'binding_count={binding_context.binding_count}; '",
            "        f'primary={binding_context.primary.provider_id}; '",
            "        f'downstream={None if downstream is None else downstream.provider_id}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_to_bound_model:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    if child.response_envelope is None:",
            "        output_text = (",
            "            f'delegated: state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    else:",
            "        downstream_text = child.response_envelope.data['output'][0]['text']",
            "        output_text = (",
            "            f'delegated: {downstream_text}; '",
            "            f'state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_inspect_result_surface:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    hidden_attrs = tuple(",
            "        name",
            "        for name in (",
            "            'invocation_result',",
            "            'preparation',",
            "            'request_envelope',",
            "            'app_home',",
            "            'plugin_source_roots',",
            "        )",
            "        if hasattr(child, name)",
            "    )",
            "    surface = 'clean' if not hidden_attrs else 'leaked:' + ','.join(hidden_attrs)",
            "    output_text = (",
            "        f'delegated surface: {surface}; '",
            "        f'state={child.invocation_state}; '",
            "        f'trace={child.trace_state}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_with_provider_override:
        response_lines = (
            "    context.invoke_bound_model_inference(",
            "        request.payload,",
            "        provider_id='ai.branespace.fixture.unbound_provider',",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'unexpected'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if handlerless:
        authority_lines = model_authority_registration_lines(
            provider_id=provider_id,
            declares_model_authority=declares_model_authority,
        )
        module_lines = (
            "from __future__ import annotations",
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "    )",
            *authority_lines,
            "",
        )
    else:
        authority_lines = model_authority_registration_lines(
            provider_id=provider_id,
            declares_model_authority=declares_model_authority,
        )
        uses_context = (
            context_aware_binding_context
            or delegate_to_bound_model
            or delegate_inspect_result_surface
            or delegate_with_provider_override
        )
        handler_signature = "request, context" if uses_context else "request"
        module_lines = (
            "from __future__ import annotations",
            "",
            f"CALL_LOG_PATH = {str(call_log_path)!r}",
            "",
            "",
            f"def handle({handler_signature}):",
            "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
            "        call_log.write('called\\n')",
            *response_lines,
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "        handler=handle,",
            "    )",
            *authority_lines,
            "",
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(module_lines),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def model_authority_registration_lines(
    *,
    provider_id: str,
    declares_model_authority: bool,
) -> tuple[str, ...]:
    if not declares_model_authority:
        return ()
    return (
        "    context.declare_model_inference_authority(",
        f"        provider_id={provider_id!r},",
        f"        provider_class={FIXTURE_MODEL_PROVIDER_CLASS!r},",
        f"        data_egress_class={FIXTURE_MODEL_DATA_EGRESS_CLASS!r},",
        f"        connection_type_id={FIXTURE_MODEL_CONNECTION_TYPE_ID!r},",
        "    )",
    )


def write_model_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "model_caller"
    module_name = "model_caller"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[MODEL_INFER_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


if __name__ == "__main__":
    unittest.main()
