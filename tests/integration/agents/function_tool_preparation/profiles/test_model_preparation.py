"""Saved profiles join the actual mounted model without inference or grants."""

from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import closing
from dataclasses import fields, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.tools.preparation.model import (
    FunctionToolModelToolsChanged,
    FunctionToolModelUnavailable,
    prepare_function_tool_model,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationEventContext,
    record_model_invocation_started_event,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    FUNCTION_TOOLS_PROFILE,
    MODEL_TOOLS_SCOPE_ID,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.integration.agents.function_tools.profiles import test_preset_commands as fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN
from tests.integration.models.inference.test_model_invocations_domain import started_kwargs
from tests.support.substrate.home import initialized_home


def upgrade_model_runtime(harness):
    """Activate changed provider bytes through the ordinary local lifecycle."""
    source = harness.root / fixture.MODEL_PLUGIN / "runtime.py"
    source.write_text(source.read_text() + "\n# New provider release, same model declarations.\n")
    manifest = source.parent / "plugin.json"
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"version": "0.2.0"}))
    asyncio.run(harness.mounted.stop())
    install_plugin(
        home=harness.home,
        plugin_id=fixture.MODEL_PLUGIN,
        plugin_source_roots=(harness.root,),
        command_origin="local.cli",
    )
    enable_plugin(home=harness.home, plugin_id=fixture.MODEL_PLUGIN, command_origin="local.cli")
    activation = activate_plugin(
        home=harness.home,
        plugin_id=fixture.MODEL_PLUGIN,
        plugin_source_roots=(harness.root,),
        command_origin="local.cli",
    )
    if not activation.activated:
        raise AssertionError(activation.failure_code)
    harness.mounted = mount_plugin_runtime(
        home=harness.home,
        source_roots=(harness.root,),
        loading_result=load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        ),
    )


class FunctionToolModelPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.FunctionToolPresetCommandTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def saved(self, *, profile=FUNCTION_TOOLS_PROFILE, empty=False):
        options = self.fixture.options(execution_profile=profile)
        saved = self.fixture.service.create(
            document=self.fixture.body() | {"execution_profile": profile},
            tool_options_snapshot_id=options.tool_options_snapshot_id,
            tool_binding_ids=[] if empty else [options.options[0].binding_id],
            **ORIGIN,
        ).preset
        with closing(connect_database(database_path(self.fixture.home))) as connection:
            return (
                SQLiteSequentialAgentRunCompositionPresetStore(connection)
                .get(saved.preset_id)
                .document
            )

    def arguments(self, document):
        return dict(
            home=self.fixture.home,
            plugin_source_roots=(self.fixture.root,),
            mounted_runtime=self.fixture.mounted,
            document=document,
        )

    def test_saved_text_and_contextual_selections_seal_exact_primary_model_and_scope(self):
        scopes = []
        for profile, scope_id, contract in (
            (FUNCTION_TOOLS_PROFILE, MODEL_TOOLS_SCOPE_ID, "model.infer.tools.v1"),
            (
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
                "model.infer.contextual_tools.v1",
            ),
        ):
            with self.subTest(profile=profile):
                document = self.saved(profile=profile)
                before = self.fixture.events()
                prepared = prepare_function_tool_model(**self.arguments(document))
                scope = prepared.authority_scope
                self.assertEqual(scope.schema_id, scope_id)
                self.assertEqual(scope.payload["tool_context"]["model_contract_id"], contract)
                scope.require_binding_set(document.function_tool_bindings)
                self.assertEqual(prepared.provider_contract.contract_id, contract)
                self.assertEqual(
                    prepared.binding_context.primary.provider_id, fixture.MODEL_PROVIDER
                )
                self.assertEqual(
                    prepared.binding_context.bindings, (prepared.binding_context.primary,)
                )
                self.assertFalse(prepared.binding_context.downstream_required)
                self.assertIsNone(prepared.binding_context.downstream)
                self.assertEqual(
                    prepared.model_compatibility_digest,
                    document.function_tool_bindings.bindings[0].payload[
                        "model_tool_compatibility_digest"
                    ],
                )
                prepared.require_current(**self.arguments(document))
                self.assertEqual(self.fixture.events(), before)
                self.assertFalse(self.fixture.computer_calls.exists())
                scopes.append(scope.digest)
        self.assertNotEqual(*scopes)

    def test_model_mode_identity_compatibility_and_options_substitution_never_prepare(self):
        document = self.saved()
        bad = [
            replace(document, model_id="unclaimed-model"),
            replace(document, model_provider_plugin_id="ai.branespace.foreign"),
        ]
        before = self.fixture.events()
        for value in bad:
            with (
                self.subTest(model=value.model_id, mode=value.execution_profile),
                self.assertRaisesRegex(
                    FunctionToolModelUnavailable, "^function_tool_model_unavailable$"
                ),
            ):
                prepare_function_tool_model(**self.arguments(value))
        self.assertEqual(self.fixture.events(), before)

    def test_saved_model_evidence_mismatch_is_typed_only_when_current_model_is_available(self):
        document = self.saved()
        binding = document.function_tool_bindings.bindings[0]
        before = self.fixture.events()
        for field in ("model_tool_compatibility_digest", "model_options_observation_digest"):
            changed = replace(
                document,
                function_tool_bindings=SavedToolBindingSet(
                    (SavedToolBinding(dict(binding.payload) | {field: "sha256:" + "e" * 64}),)
                ),
            )
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(FunctionToolModelToolsChanged, "^profile_tools_changed$"),
            ):
                prepare_function_tool_model(**self.arguments(changed))
        with self.assertRaisesRegex(FunctionToolModelToolsChanged, "^profile_tools_changed$"):
            prepare_function_tool_model(
                **self.arguments(
                    replace(document, execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
                )
            )
        self.fixture.unavailable.touch()
        with self.assertRaisesRegex(
            FunctionToolModelUnavailable, "^function_tool_model_unavailable$"
        ):
            prepare_function_tool_model(**self.arguments(changed))
        self.assertEqual(self.fixture.events(), before)

    def test_empty_selection_still_requires_exact_compatible_available_model(self):
        document = self.saved(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE, empty=True)
        prepared = prepare_function_tool_model(**self.arguments(document))
        self.assertEqual(prepared.authority_scope.schema_id, CONTEXTUAL_MODEL_TOOLS_SCOPE_ID)
        self.fixture.unavailable.touch()
        with self.assertRaises(FunctionToolModelUnavailable):
            prepared.require_current(**self.arguments(document))
        with self.assertRaises(FunctionToolModelUnavailable):
            prepare_function_tool_model(**self.arguments(replace(document, model_id="unclaimed")))

    def test_activated_model_upgrade_reports_changed_saved_observation_without_effects(self):
        document = self.saved()
        original = prepare_function_tool_model(**self.arguments(document))
        upgrade_model_runtime(self.fixture)
        before = self.fixture.events()
        # The same model and tool contract remain available on the new artifact.
        current = prepare_function_tool_model(
            **self.arguments(replace(document, function_tool_bindings=SavedToolBindingSet(())))
        )
        self.assertEqual(current.model_compatibility_digest, original.model_compatibility_digest)
        self.assertNotEqual(
            current.model_options_observation_digest, original.model_options_observation_digest
        )
        self.assertNotEqual(current.provider_activation, original.provider_activation)
        with self.assertRaisesRegex(FunctionToolModelToolsChanged, "^profile_tools_changed$"):
            prepare_function_tool_model(**self.arguments(document))
        self.assertEqual(self.fixture.events(), before)
        self.assertFalse(self.fixture.computer_calls.exists())

    def test_source_edit_preserves_published_model_but_stop_and_remount_invalidate_it(self):
        document = self.saved()
        prepared = prepare_function_tool_model(**self.arguments(document))
        manifest_path = self.fixture.root / fixture.MODEL_PLUGIN / "plugin.json"
        source = manifest_path.read_text()
        raw = json.loads(source)
        manifest_path.write_text(json.dumps(raw | {"name": "Changed model source"}))
        # Source discovery is not publication of a different running release.
        prepared.require_current(**self.arguments(document))
        manifest_path.write_text(source)
        asyncio.run(self.fixture.mounted.stop())
        with self.assertRaises(FunctionToolModelUnavailable):
            prepared.require_current(**self.arguments(document))
        mounted = mount_plugin_runtime(
            home=self.fixture.home,
            source_roots=(self.fixture.root,),
            loading_result=prepared.generation,
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        # Even a remount of the same loading-result object is a different owner.
        with self.assertRaises(FunctionToolModelUnavailable):
            prepared.require_current(**(self.arguments(document) | {"mounted_runtime": mounted}))

    def test_conflicting_runtime_evidence_and_delegation_reject_before_options_resolution(self):
        document = self.saved()
        runtime = self.fixture.mounted.loading_result_for_host(
            app_home=self.fixture.home, source_roots=(self.fixture.root,)
        )
        authority = runtime.model_inference_authorities[0]
        sidecar = next(
            item
            for item in runtime.provider_contract_sidecars
            if item.contract_id == "model.infer.tools.v1"
        )
        changes = [
            replace(runtime, model_inference_authorities=authorities)
            for authorities in (
                (authority, authority),
                (replace(authority, data_egress_class="delegated"),),
                (replace(authority, provider_class="composite_model"),),
            )
        ]
        changes.append(
            replace(
                runtime,
                provider_contract_sidecars=runtime.provider_contract_sidecars
                + (replace(sidecar, contract_digest="sha256:" + "e" * 64),),
            )
        )
        for changed in changes:
            with (
                patch.object(self.fixture.mounted, "loading_result_for_host", return_value=changed),
                patch(
                    "branespace.app.services.agents.tools.preparation.model.resolve_model_provider_option",
                    side_effect=AssertionError("must reject before options"),
                ) as options,
                self.assertRaises(FunctionToolModelUnavailable),
            ):
                prepare_function_tool_model(**self.arguments(document))
            options.assert_not_called()


class FunctionToolModelInvocationMetadataTests(unittest.TestCase):
    def test_model_event_adapter_writes_only_matching_tool_contract_metadata(self):
        with TemporaryDirectory() as directory:
            home = initialized_home(Path(directory))
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=())
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection)
                before = events.list_events()
                for request, scope in (
                    ("model.infer.request.tools.v1", MODEL_TOOLS_SCOPE_ID),
                    ("model.infer.request.contextual_tools.v1", CONTEXTUAL_MODEL_TOOLS_SCOPE_ID),
                ):
                    values = started_kwargs() | {
                        "request_schema_id": request,
                        "authority_scope_schema_id": scope,
                    }
                    context = ModelInvocationEventContext(
                        **{
                            item.name: values[item.name]
                            for item in fields(ModelInvocationEventContext)
                        }
                    )
                    started = record_model_invocation_started_event(
                        app_home=home, context=context, runtime_snapshot=runtime
                    )
                    terminal = record_model_invocation_terminal_event(
                        runtime_snapshot=runtime,
                        app_home=home,
                        context=context,
                        terminal_state="completed",
                        terminal_reason="model_response_valid",
                        provider_error_type=None,
                        provider_error_reason=None,
                        response_error=None,
                    )
                    for event in (started, terminal):
                        self.assertEqual(event.payload["request_schema_id"], request)
                        self.assertEqual(
                            event.payload["response_schema_id"], "model.infer.response.tools.v1"
                        )
                        self.assertEqual(event.payload["authority_scope_schema_id"], scope)
                        self.assertIs(event.payload["payload_persisted"], False)
                        self.assertIs(event.payload["response_data_persisted"], False)
                        self.assertNotIn("tool_definitions", event.payload)
                        self.assertNotIn("tool_exchange", event.payload)
                self.assertEqual(len(events.list_events()), len(before) + 4)
