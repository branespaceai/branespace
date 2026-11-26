from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli_fixture
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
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
from tests.support.substrate.cli import LocalCliTestCase
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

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
            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).traces
            parent_request = traced.invocation_result.request_envelope
            assert parent_request is not None
            parent_terminal = read_model_invocation_terminal_event_after(
                storage_provider=sqlite_storage_provider(app_home),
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
            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).traces
            parent_request = traced.invocation_result.request_envelope
            assert parent_request is not None
            parent_terminal = read_model_invocation_terminal_event_after(
                storage_provider=sqlite_storage_provider(app_home),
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
                storage_provider=sqlite_storage_provider(app_home),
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
                traces = list_capability_invocation_traces(
                    storage_provider=sqlite_storage_provider(app_home), home=app_home
                ).traces
                parent_request = traced.invocation_result.request_envelope
                assert parent_request is not None
                parent_terminal = read_model_invocation_terminal_event_after(
                    storage_provider=sqlite_storage_provider(app_home),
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


class SelectedCompositeDelegationContract:
    def configure(self, *, child_grant=True, **primary_options):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.extensions.management.lifecycle import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.models.model_inference_authority import (
            ModelInferenceAuthorityScope,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.support.models import inference_provider as fixture

        if not hasattr(self, "provider"):
            selected = self.enterContext(select_core_storage(self.home))
            self.provider = selected.conversation_storage()
        self.plugins = self.root / "composite-plugins"
        self.primary_calls = self.root / "primary-calls"
        self.child_calls = self.root / "child-calls"
        write_model_provider_fixture(
            self.plugins,
            call_log_path=self.primary_calls,
            delegate_to_bound_model=True,
            requires_model_infer=True,
            **primary_options,
        )
        write_model_provider_fixture(
            self.plugins,
            plugin_dir_name="downstream_model_provider",
            plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            call_log_path=self.child_calls,
        )
        write_model_caller_fixture(self.plugins)
        for plugin_id in (
            MODEL_PROVIDER_PLUGIN_ID,
            DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            MODEL_CALLER_PLUGIN_ID,
        ):
            for command in (install_plugin, enable_plugin, activate_plugin):
                arguments = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=self.provider,
                )
                if command is not enable_plugin:
                    arguments["plugin_source_roots"] = (self.plugins,)
                command(**arguments)
        grants = [
            (MODEL_CALLER_PLUGIN_ID, MODEL_PROVIDER_ID, MODEL_PROVIDER_PLUGIN_ID, True),
            (
                MODEL_CALLER_PLUGIN_ID,
                DOWNSTREAM_MODEL_PROVIDER_ID,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                False,
            ),
        ]
        if child_grant:
            grants.append(
                (
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    False,
                )
            )
        for caller, provider, plugin, composite in grants:
            authority = ModelInferenceAuthorityScope.from_parts(
                provider_id=provider,
                provider_plugin_id=plugin,
                provider_class="composite_model"
                if composite
                else fixture.FIXTURE_MODEL_PROVIDER_CLASS,
                model_id="deterministic.echo",
                data_egress_class="delegated"
                if composite
                else fixture.FIXTURE_MODEL_DATA_EGRESS_CLASS,
                connection_type_id=None if composite else fixture.FIXTURE_MODEL_CONNECTION_TYPE_ID,
            )
            with self.provider.session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                ).grant(
                    caller_plugin_id=caller,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="test-user",
                )

    def invoke(self, *, provider=None):
        return invoke_model_inference_with_trace(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=model_request("private composite input"),
            provider_id=MODEL_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            plugin_source_roots=(self.plugins,),
        )

    def evidence(self, traced):
        invocation_id = traced.invocation_result.request_envelope.invocation_id
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            terminal = session.events.list_events_by_type(
                event_types=(
                    "kernel.model.invocation.completed",
                    "kernel.model.invocation.failed",
                    "kernel.model.invocation.response_invalid",
                ),
                invocation_id=invocation_id,
            )
            all_events = session.events.list_events()
            relations = tuple(
                row.relation
                for row in session.relations.read_results_by_types(
                    relation_types=(DELEGATED_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=100,
                )
            )
        return terminal, relations, all_events

    def test_selected_composite_commits_parent_child_provenance(self):
        self.configure()
        from branespace.app.services.models.inference import delegation_runtime

        original, scopes = delegation_runtime._delegation_write, []

        @contextmanager
        def owned(controller):
            with (
                patch.object(
                    type(self.provider),
                    "session",
                    side_effect=AssertionError("helper opened raw storage"),
                ),
                original(controller) as values,
            ):
                scopes.append(values[1])
                yield values

        with patch.object(delegation_runtime, "_delegation_write", owned):
            traced = self.invoke()
        self.assertEqual(len(scopes), 2)
        self.assertIsNot(scopes[0], scopes[1])
        self.assertEqual(traced.invocation_result.invocation_state, "succeeded", traced)
        self.assertEqual(traced.trace_state, "recorded")
        terminal, relations, events = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(len(relations), 1)
        by_id = {e.id: e for e in events}
        participants = {p.role: by_id[p.target_id] for p in relations[0].participants}
        self.assertEqual(participants["parent_model_invocation_event"], terminal[0])
        child = participants["child_model_inference_trace_event"]
        intent = participants["delegation_intent_event"]
        self.assertLess(intent.sequence, child.sequence)
        self.assertLess(child.sequence, terminal[0].sequence)
        self.assertEqual(child.payload["selected_provider_id"], DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertEqual(self.child_calls.read_text(), "called\n")
        self.assertNotIn("private composite input", repr(events))

    def test_denied_child_has_failed_parent_and_no_child_dispatch(self):
        self.configure(child_grant=False)
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, events = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(len(relations), 1)
        child = next(
            e
            for e in events
            if e.event_type == "kernel.capability.invocation.traced"
            and e.actor_id == MODEL_PROVIDER_PLUGIN_ID
        )
        self.assertEqual(child.payload["invocation_state"], "admission_denied")
        self.assertFalse(self.child_calls.exists())
        self.assertEqual(self.primary_calls.read_text(), "called\n")

    def test_second_child_attempt_poisons_parent_without_repeating_child(self):
        self.configure(delegate_twice=True)
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(relations, ())
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def test_child_model_substitution_prevents_child_dispatch(self):
        self.configure(delegate_with_model_override=True)
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(relations, ())
        self.assertFalse(self.child_calls.exists())

    def test_missing_child_attempt_cannot_complete_parent(self):
        self.configure(skip_bound_model=True)
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(relations, ())
        self.assertFalse(self.child_calls.exists())

    def test_child_trace_cannot_substitute_another_invocation_identity(self):
        self.configure()
        provider = self.provider
        changed = []

        class SubstitutedTraceProvider:
            def __getattr__(self, name):
                return getattr(provider, name)

            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original = session.events.append

                    def append(**values):
                        if (
                            values["event_type"] == "kernel.capability.invocation.traced"
                            and values["actor_id"] == MODEL_PROVIDER_PLUGIN_ID
                        ):
                            values["payload"] = dict(
                                values["payload"], invocation_id="unrelated-invocation"
                            )
                            changed.append(True)
                        return original(**values)

                    session.events.append = append
                    yield session

        traced = self.invoke(provider=SubstitutedTraceProvider())
        self.assertEqual(changed, [True])
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(terminal[0].payload["terminal_state"], "failed")
        self.assertEqual(relations, ())
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def test_foreign_captured_history_cannot_settle_parent(self):
        from uuid import uuid4

        from branespace.app.services.models.inference import commands

        self.configure()
        original = commands.composite_delegation_controller_from_prepared
        replaced_history = []

        def controller(*args, **kwargs):
            current = original(*args, **kwargs)
            if current is None:
                return None
            child = current._invoke_child

            def invoke_child(payload):
                result = child(payload)
                current.history = replace(
                    current.history,
                    identity=replace(current.history.identity, store_id=str(uuid4())),
                )
                replaced_history.append(True)
                return result

            current._invoke_child = invoke_child
            return current

        with patch.object(
            commands, "composite_delegation_controller_from_prepared", side_effect=controller
        ):
            traced = self.invoke()
        self.assertEqual(replaced_history, [True])
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(terminal, ())
        self.assertEqual(relations, ())
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def test_existing_parent_terminal_prevents_a_second_terminal_or_output(self):
        from branespace.app.services.models.inference import commands
        from branespace.app.services.models.inference.invocation_events import (
            record_model_invocation_terminal_event_in_current_transaction,
        )
        from branespace.kernel.domain.models.model_invocations import MODEL_RESPONSE_VALID_REASON

        self.configure()
        original = commands.composite_delegation_controller_from_prepared
        existing = []

        def controller(*args, **kwargs):
            current = original(*args, **kwargs)
            if current is None:
                return None
            child = current._invoke_child

            def invoke_child(payload):
                result = child(payload)
                with self.provider.session() as session, session.transaction() as scope:
                    session.require_participants(scope)
                    session.history.require_current(current.history, scope=scope)
                    existing.append(
                        record_model_invocation_terminal_event_in_current_transaction(
                            events=session.events,
                            context=kwargs["model_event_context"],
                            terminal_state="completed",
                            terminal_reason=MODEL_RESPONSE_VALID_REASON,
                            provider_error_type=None,
                            provider_error_reason=None,
                            response_error=None,
                        )
                    )
                return result

            current._invoke_child = invoke_child
            return current

        with patch.object(
            commands, "composite_delegation_controller_from_prepared", side_effect=controller
        ):
            traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "outcome_unknown")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertEqual(traced.trace_state, "failed")
        terminal, relations, _ = self.evidence(traced)
        self.assertEqual(len(existing), 1)
        self.assertEqual(terminal, tuple(existing))
        self.assertEqual(relations, ())
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertEqual(self.child_calls.read_text(), "called\n")

    def faulted_delegation(self, *, target, fault):
        from branespace.app.services.models.inference import commands, delegation_runtime
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        self.configure()
        provider = self.provider
        intercepted = []

        active = False
        method = (
            "record_delegation_intent_event"
            if target == "intent"
            else "finalize_composite_model_delegation"
        )
        original_operation = getattr(delegation_runtime, method)

        def operation(**values):
            nonlocal active
            active = True
            try:
                return original_operation(**values)
            finally:
                active = False

        class InterruptedProvider:
            def __getattr__(self, name):
                return getattr(provider, name)

            @contextmanager
            def phase_session(self, **options):
                selected = active and not intercepted
                try:
                    with provider.phase_session(**options) as owner:

                        class Phase:
                            def __getattr__(self, name):
                                return getattr(owner, name)

                            @contextmanager
                            def admitted_transaction(self, **kwargs):
                                try:
                                    with owner.admitted_transaction(**kwargs) as values:
                                        yield values
                                        if selected:
                                            intercepted.append(target)
                                            if fault in (
                                                "rollback",
                                                "rollback_ack",
                                                "rollback_cleanup",
                                            ):
                                                raise ConversationStorageError(
                                                    "private rollback diagnostic"
                                                )
                                except ConversationStorageError:
                                    if selected and fault == "rollback_ack":
                                        raise TransactionRollbackOutcomeUnknownError(
                                            "private rollback diagnostic"
                                        ) from None
                                    raise
                                if selected and fault == "commit_ack":
                                    raise TransactionCommitOutcomeUnknownError(
                                        "private commit diagnostic"
                                    )

                        yield Phase()
                finally:
                    if selected and fault in ("cleanup", "rollback_cleanup"):
                        raise RuntimeError("private cleanup diagnostic")

        boundary = delegation_runtime if target == "intent" else commands
        with patch.object(boundary, method, operation):
            traced = self.invoke(provider=InterruptedProvider())
        self.assertEqual(intercepted, [target])
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertNotIn("private", traced.invocation_result.invocation_reason)
        terminal, relations, events = self.evidence(traced)
        intent = [
            e for e in events if e.event_type == "kernel.model.inference.delegation.intent_recorded"
        ]
        if target == "intent":
            self.assertFalse(self.child_calls.exists())
            self.assertEqual(len(intent), 0 if fault == "rollback" else 1)
            self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(len(terminal), 1)
            self.assertEqual(terminal[0].payload["terminal_state"], "failed")
            self.assertEqual(relations, ())
        else:
            self.assertEqual(self.child_calls.read_text(), "called\n")
            if fault == "rollback":
                self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
                self.assertEqual(len(terminal), 1)
                self.assertEqual(terminal[0].payload["terminal_state"], "failed")
                self.assertEqual(relations, ())
            else:
                self.assertEqual(traced.invocation_result.invocation_state, "outcome_unknown")
                self.assertEqual(traced.trace_state, "failed")
                self.assertIn("unconfirmed", traced.invocation_result.invocation_reason)
                expected = 0 if fault in ("rollback_ack", "rollback_cleanup") else 1
                self.assertEqual(len(terminal), expected)
                self.assertEqual(len(relations), expected)
                if terminal:
                    self.assertEqual(terminal[0].payload["terminal_state"], "completed")
                parent_id = traced.invocation_result.request_envelope.invocation_id
                self.assertFalse(
                    any(
                        e.event_type == "kernel.capability.invocation.traced"
                        and e.payload.get("invocation_id") == parent_id
                        for e in events
                    )
                )

    def test_intent_rollback_prevents_child_dispatch(self):
        self.faulted_delegation(target="intent", fault="rollback")

    def test_unacknowledged_intent_commit_prevents_child_dispatch(self):
        self.faulted_delegation(target="intent", fault="commit_ack")

    def test_unconfirmed_intent_cleanup_prevents_child_dispatch(self):
        self.faulted_delegation(target="intent", fault="cleanup")

    def test_settlement_rollback_records_one_failed_parent(self):
        self.faulted_delegation(target="settlement", fault="rollback")

    def test_unacknowledged_settlement_preserves_unknown_without_second_terminal(self):
        self.faulted_delegation(target="settlement", fault="commit_ack")

    def test_unconfirmed_settlement_cleanup_preserves_unknown_without_second_terminal(self):
        self.faulted_delegation(target="settlement", fault="cleanup")

    def test_failed_rollback_cleanup_does_not_start_a_replacement_terminal(self):
        self.faulted_delegation(target="settlement", fault="rollback_cleanup")

    def test_unacknowledged_rollback_does_not_invent_failed_terminal(self):
        self.faulted_delegation(target="settlement", fault="rollback_ack")


class SQLiteSelectedCompositeDelegationTests(SelectedCompositeDelegationContract, LocalCliTestCase):
    setUp = cli_fixture.SQLiteSelectedConversationCliTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedCompositeDelegationTests(
    SelectedCompositeDelegationContract,
    cli_fixture.PostgreSQLTLSFixture,
    unittest.TestCase,
):
    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    run_cli = cli_fixture.PostgreSQLSelectedConversationCliTests.run_cli


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOwnedCompositeTests(SelectedCompositeDelegationContract, unittest.TestCase):
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.PostgreSQLRuntimeStorageTests.setUp(self)
        self.root = self.home


class _NativeCompositeFixture:
    def setUp(self):
        from branespace.bootstrap.home.paths import ensure_home
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.root = self.home
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        provider = fixture.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(provider, expected_history=history)


class MySQLOwnedCompositeTests(
    SelectedCompositeDelegationContract, _NativeCompositeFixture, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class OracleOwnedCompositeTests(
    SelectedCompositeDelegationContract, _NativeCompositeFixture, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerOwnedCompositeTests(
    SelectedCompositeDelegationContract,
    _NativeCompositeFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()
