from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_model_invocation_delegated_model_inference_links,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationTargetType,
)
from tests.support.models.inference_invocations import (
    assert_delegation_relation_participants,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    grant_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


class ModelInferenceInvocationTests(unittest.TestCase):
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
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated relation"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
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
        assert_delegation_relation_participants(
            self,
            delegation_relations[0],
            parent_event_id=parent_terminal.event_id,
            child_trace_event_id=child_trace.event_id,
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
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("delegated denied relation"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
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
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertEqual(child_trace.invocation_state, "admission_denied")
        self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertFalse(downstream_call_log_exists)
        self.assertEqual(len(delegation_relations), 1)
        self.assertEqual(inspected.relation_count, 1)
        self.assertIsNone(inspected.relations[0].relation_error)
        self.assertIsNone(inspected.relations[0].child_trace_event.invocation_id)
        assert_delegation_relation_participants(
            self,
            delegation_relations[0],
            parent_event_id=parent_terminal.event_id,
            child_trace_event_id=child_trace.event_id,
        )

    def test_bound_model_delegation_records_relation_for_failed_child_traces(
        self,
    ) -> None:
        cases = (
            {
                "name": "provider_failed",
                "expected_state": "provider_failed",
                "downstream_options": {
                    "raises_provider_error": True,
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
                grant_model_infer(app_home)
                grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request(f"delegated {case['name']} relation"),
                    provider_id=MODEL_PROVIDER_ID,
                    downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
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
            self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
            self.assertIsNone(traced.invocation_result.response_envelope)
            self.assertEqual(child_trace.invocation_state, case["expected_state"])
            self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
            self.assertEqual(len(delegation_relations), 1)
            assert_delegation_relation_participants(
                self,
                delegation_relations[0],
                parent_event_id=parent_terminal.event_id,
                child_trace_event_id=child_trace.event_id,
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


if __name__ == "__main__":
    unittest.main()
