"""Saved revision and actual selected computer join the mounted function-tool roles."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_reviews import (
    FunctionToolGrantReviews,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.integration.agents.function_tools.execution.test_session_authority import (
    initialize_session,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tests.support.agents.sequential.runtime import COMPUTER_PLUGIN_ID, _write_computer_plugin
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolProfilePreparationTests(unittest.TestCase):
    def harness(
        self,
        *,
        native=False,
        profile=FUNCTION_TOOLS_PROFILE,
        construction=False,
        construction_fails=False,
        model_policy=None,
        initialize_model_session=False,
    ):
        harness = fixture.FunctionToolModelMoveTests()
        self.addCleanup(harness.doCleanups)
        artifacts = (
            ()
            if profile == FUNCTION_TOOLS_PROFILE
            else (
                {
                    "type": "artifact",
                    "artifact_id": str(uuid4()),
                    "artifact_version_id": str(uuid4()),
                    "content_object_id": hashlib.sha256(b"x").hexdigest(),
                    "display_name": "context.txt",
                    "media_type": "text/plain",
                    "size_bytes": 1,
                    "encoding": "base64",
                    "data": "eA==",
                },
            )
        )
        harness.setUp(
            profile=profile,
            artifacts=artifacts,
            model_policy=model_policy,
            session_initializer=initialize_session if initialize_model_session else None,
        )
        shutil.copytree(
            REPOSITORY_ROOT / "plugins" / "core.computer_resources",
            harness.root / "core.computer_resources",
        )
        harness.computer_calls = harness.home / "fixture-computer-calls"
        _write_computer_plugin(
            harness.root,
            response_payload={"schema_version": 1, "outcome": "cancelled"},
            call_log_path=harness.computer_calls,
        )
        for plugin_id in ("ai.branespace.core.computer_resources", COMPUTER_PLUGIN_ID):
            install_enable_activate_plugin(harness.home, plugin_id, harness.root)
        if native:
            FunctionToolProfilePreparationTests.install_native(self, harness)
        if construction:
            from tests.support.agents.sequential.runtime import (
                RESPONSE_CONSTRUCTION_PLUGIN_ID,
                _copy_response_construction_provider,
            )

            _copy_response_construction_provider(harness.root)
            if construction_fails:
                handler = (
                    harness.root
                    / "provider_public_text_link_filter"
                    / "public_text_link_filter_provider.py"
                )
                handler.write_text(
                    handler.read_text().replace(
                        '    try:\n        payload = object.__getattribute__(request, "payload")',
                        '    raise RuntimeError("private filter failure")\n'
                        '    try:\n        payload = object.__getattribute__(request, "payload")',
                    )
                )
            install_enable_activate_plugin(
                harness.home, RESPONSE_CONSTRUCTION_PLUGIN_ID, harness.root
            )
        asyncio.run(harness.mounted.stop())
        harness.mounted = mount_plugin_runtime(
            home=harness.home,
            source_roots=(harness.root,),
            loading_result=load_plugin_runtime_providers(
                home=harness.home, plugin_source_roots=(harness.root,)
            ),
        )
        resources = harness.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )
        self.assertEqual(len(resources), 1)
        harness.computer_reference = resources[0].descriptor.resource_reference
        selection = (
            harness.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=harness.computer_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        harness.document = replace(harness.document, computer_selection_id=selection)
        if native:
            harness.document = replace(
                harness.document,
                image_generation_provider_id="ai.fixture.native.image_generate",
                image_generation_provider_plugin_id="ai.fixture.native",
                image_generation_model_id="fixture.native",
                web_search_provider_id="ai.fixture.native.web_search",
                web_search_provider_plugin_id="ai.fixture.native",
                web_search_model_id="fixture.native",
            )
        harness.preset_service = SequentialAgentRunCompositionPresetService(
            presets=SQLiteSequentialAgentRunCompositionPresetStore(harness.connection),
            events=harness.events,
            transactions=harness.transactions,
            revision_use=SQLiteAgentSessionTurnStore(harness.connection),
        )
        harness.preset = harness.preset_service.create(
            preset_id="preset_" + uuid4().hex,
            document=harness.document,
            timestamp=TIME,
            **ORIGIN,
        ).record
        return harness

    def install_native(self, harness, *, handler_source=None):
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.tools", harness.root / "core.tools")
        install_enable_activate_plugin(harness.home, "ai.branespace.core.tools", harness.root)
        claims = {
            "image.generate": {
                "steward_plugin_id": "ai.branespace.core.tools",
                "contract_id": IMAGE_GENERATE_CONTRACT_ID,
                "contract_digest": IMAGE_GENERATE_CONTRACT_DIGEST,
            },
            "web.search": {
                "steward_plugin_id": "ai.branespace.core.tools",
                "contract_id": WEB_SEARCH_CONTRACT_ID,
                "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
            },
        }
        manifest = base_manifest_data(
            plugin_id="ai.fixture.native",
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": capability, "risk_class": "high", "contract_references": [claim]}
                    for capability, claim in claims.items()
                ],
                "requires": [],
            },
        )
        harness.native_control = harness.home / "fixture-native-availability"
        manifest["runtime_artifacts"] = ["runtime.py"]
        harness.native_control.write_text("available")
        handler_source = handler_source or (
            "def handler(request, context):\n"
            '    raise AssertionError("Native effects must not run during preparation")\n'
        )
        options_fixture._install(
            harness.root,
            harness.home,
            "ai.fixture.native",
            manifest,
            f"""
from pathlib import Path
{handler_source}
def resolver(capability, provider):
    def options(query, context):
        return {{"schema_id": "agent.tool.provider_options.v1", "schema_version": 1,
            "provider_id": provider, "provider_plugin_id": "ai.fixture.native",
            "capability_name": capability, "options": [{{"model_id": "fixture.native",
                "availability": Path({str(harness.native_control)!r}).read_text()}}]}}
    return options
def register(context):
    for capability, claim in {claims!r}.items():
        provider = "ai.fixture.native." + capability.replace(".", "_")
        context.provide_capability(provider_id=provider, capability_name=capability,
            risk_class="high", handler=handler)
        context.declare_provider_contract(provider_id=provider, **claim)
        context.declare_agent_tool_authority(provider_id=provider, capability_name=capability,
            provider_class="deterministic_test", data_egress_class="none")
        context.declare_agent_tool_provider_options(provider_id=provider, capability_name=capability,
            resolver=resolver(capability, provider))
""",
        )

    def arguments(self, harness):
        return dict(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            preset_id=harness.preset.preset_id,
            expected_revision=harness.preset.revision,
        )

    def computer(self, harness):
        catalog = harness.mounted.computer_resources
        raw = catalog.prepare_resource_for_challenge(
            resource_reference=harness.computer_reference,
            durable_quarantined_physical_resource_lock_ids=(),
        )
        computer = prepare_sequential_run_computer_resource(
            app_home=harness.home,
            storage_provider=runtime_storage_provider(harness.home, harness.mounted.loading_result),
            catalog=catalog,
            prepared_resource=raw,
            presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            challenge_token=SequentialRunChallengeToken.generate().to_transport_value(),
        )
        self.addCleanup(computer._revoke_initial_challenge_preparation)
        return computer

    def replace_profile(self, harness, **values):
        harness.preset = harness.preset_service.replace(
            preset_id=harness.preset.preset_id,
            expected_revision=harness.preset.revision,
            document=replace(harness.preset.document, **values),
            timestamp="2026-09-06T12:01:00.000Z",
            **ORIGIN,
        ).record
        return harness.preset

    def test_native_web_and_image_profile_reports_changed_selected_plugin_before_any_call(self):
        harness = self.harness(native=True)
        saved = harness.preset.document.function_tool_bindings
        (tool,) = saved.bindings
        old_release = replace(
            tool, payload=dict(tool.payload, runtime_artifact_revision="sha256:" + "f" * 64)
        )
        self.replace_profile(
            harness, function_tool_bindings=replace(saved, bindings=(old_release,))
        )
        before = harness.events.list_events()
        with self.assertRaises(profile_module.FunctionToolProfileToolsChanged):
            prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])

        self.replace_profile(harness, function_tool_bindings=saved)
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        self.assertIsNotNone(prepared.web_search)
        self.assertIsNotNone(prepared.image_generation)

    def test_saved_revision_current_worker_and_selected_computer_build_exact_v2_without_effects(
        self,
    ):
        harness = self.harness()
        before = harness.events.list_events()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(prepared.record, harness.preset)
        self.assertEqual(prepared.computer_resource_reference, harness.computer_reference)
        self.assertEqual(len(prepared.projections), 1)
        self.assertIsNone(prepared.image_generation)
        self.assertIsNone(prepared.web_search)
        prepared.require_current()
        computer = self.computer(harness)
        binding = prepared.bind_memory_disabled(computer=computer)
        self.assertEqual(binding.payload["schema_id"], "agent.run.sequential.binding.v2")
        self.assertEqual(binding.payload["computer_binding"], computer.binding)
        self.assertEqual(
            binding.payload["model_tools_authority_scope"],
            prepared.agent.model.authority_scope.payload,
        )
        self.assertEqual(
            binding.payload["function_tool_binding_set_digest"], harness.bindings.digest
        )
        self.assertEqual(
            binding.payload["agent_settings_revision"], prepared.worker_settings.payload["revision"]
        )
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

        # Only this separate explicit fixture-consent call creates the session.
        claim = initialize_session(
            home=harness.home,
            binding=binding,
            computer=computer,
            storage_provider=computer._storage_provider,
        )
        self.assertEqual(claim.binding, binding)
        self.assertEqual(claim.delegation.scope.payload["policy_digest"], computer.policy.digest)
        self.assertEqual(claim.delegation.scope.payload["allowance_total"], 1)
        self.assertEqual(harness.store.list_moves_for_run(claim.run.id), ())

    def test_replacement_and_deletion_never_reuse_the_prepared_revision(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        self.replace_profile(harness, display_name="Explicitly replaced")
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        current = prepare_function_tool_profile(**self.arguments(harness))
        self.assertNotEqual(current.record.revision, prepared.record.revision)
        harness.preset_service.delete(
            preset_id=harness.preset.preset_id,
            expected_revision=harness.preset.revision,
            timestamp="2026-09-06T12:02:00.000Z",
            **ORIGIN,
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            current.require_current()
        self.assertEqual(harness.requests(), [])

    @staticmethod
    def replace_worker_settings(harness, activation):
        from branespace.kernel.domain.extensions.plugin_settings import (
            PluginSettingsSchemaArtifact,
            validate_plugin_settings_document,
        )
        from branespace.kernel.services.extensions.plugin_settings.service import (
            PluginSettingsService,
        )

        schema = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
        artifact = PluginSettingsSchemaArtifact(
            plugin_id=activation.plugin_id,
            plugin_version=activation.version,
            manifest_digest=activation.manifest_digest,
            schema=schema,
        )
        store = SQLitePluginSettingsStore(harness.connection)
        previous = store.get(plugin_id=activation.plugin_id)
        return PluginSettingsService(
            settings=store, events=harness.events, transactions=harness.transactions
        ).replace(
            schema_artifact=artifact,
            document=validate_plugin_settings_document(settings={}, schema=schema),
            expected_revision=previous.revision if previous else None,
            actor_id="fixture-settings-user",
            current_schema_artifact=lambda: artifact,
        )

    def test_worker_settings_revision_drift_invalidates_the_original_preparation(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        activation = prepared.agent.caller_activation
        self.replace_worker_settings(harness, activation)
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        current = prepare_function_tool_profile(**self.arguments(harness))
        self.assertNotEqual(current.worker_settings, prepared.worker_settings)
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        self.assertEqual(harness.requests(), [])

    def test_unselected_computer_and_unavailable_native_roles_are_not_dropped(self):
        harness = self.harness()
        self.replace_profile(
            harness, computer_selection_id=ComputerSelectionId("sha256:" + "f" * 64)
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepare_function_tool_profile(**self.arguments(harness))
        self.replace_profile(
            harness,
            computer_selection_id=harness.document.computer_selection_id,
            web_search_provider_id="ai.example.missing.search",
            web_search_provider_plugin_id="ai.example.missing",
            web_search_model_id="missing",
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_computer_revocation_and_disable_reject_but_source_edits_retain_loaded_release(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        computer = self.computer(harness)
        computer._revoke_initial_challenge_preparation()
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.bind_memory_disabled(computer=computer)
        computer = self.computer(harness)
        path = next(
            path
            for path in harness.root.rglob("plugin.json")
            if json.loads(path.read_text())["id"] == COMPUTER_PLUGIN_ID
        )
        path.write_text(
            json.dumps(json.loads(path.read_text()) | {"name": "Changed computer source"})
        )
        binding = prepared.bind_memory_disabled(computer=computer)
        self.assertEqual(binding.payload["computer_binding"], computer.binding)
        disable_plugin(
            home=harness.home,
            plugin_id=COMPUTER_PLUGIN_ID,
            plugin_source_roots=(harness.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.bind_memory_disabled(computer=computer)
        self.assertFalse(harness.computer_calls.exists())

    def test_tool_source_edits_retain_projection_until_canonical_disable_without_disclosure(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        path = harness.root / options_fixture.PROVIDER_PLUGIN / "plugin.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"name": "Changed tool source"}))
        prepared.require_current()
        current = prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(current.projections, prepared.projections)
        disable_plugin(
            home=harness.home,
            plugin_id=options_fixture.PROVIDER_PLUGIN,
            plugin_source_roots=(harness.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            current.require_current()
        self.assertEqual(harness.requests(), [])

    def test_explicit_bound_memory_is_unavailable_in_this_lane_without_downgrade(self):
        harness = self.harness()
        self.replace_profile(
            harness,
            memory_mode=SequentialAgentRunMemoryMode.BOUND,
            memory_plugin_id="ai.example.memory",
            memory_scope_id="scope",
            memory_recall_provider_id="ai.example.memory.recall",
            memory_observe_provider_id="ai.example.memory.observe",
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepare_function_tool_profile(**self.arguments(harness))
        self.assertIs(harness.preset.document.memory_mode, SequentialAgentRunMemoryMode.BOUND)
        self.assertEqual(harness.requests(), [])

    def test_revision_change_during_preparation_prevents_publication_and_cross_thread_use(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            pool.submit(prepared.require_current).result()
        from branespace.app.services.agents.tools.preparation import profile as module

        original = module._projections
        # A retained configuration performs no projection callback. Move to an
        # uncached saved revision so the mutation races actual cold publication.
        self.replace_profile(harness, display_name="Start a fresh compilation")

        def changed(*args, **values):
            value = original(*args, **values)
            self.replace_profile(harness, display_name="Changed during preparation")
            return value

        with (
            patch.object(module, "_projections", side_effect=changed) as projections,
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(projections.call_count, 1)
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        self.assertEqual(harness.requests(), [])

    def test_native_options_are_retained_until_settings_change_and_disable_invalidates(self):
        harness = self.harness(native=True)
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        binding = prepared.bind_memory_disabled(computer=self.computer(harness))
        self.assertEqual(binding.image_generation_binding, prepared.image_generation.binding)
        self.assertEqual(binding.web_search_binding, prepared.web_search.binding)
        harness.native_control.write_text("unavailable")
        prepared.require_current()
        self.replace_worker_settings(harness, prepared.agent.caller_activation)
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepare_function_tool_profile(**self.arguments(harness))
        harness.native_control.write_text("available")
        current = prepare_function_tool_profile(**self.arguments(harness))
        current.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        path = harness.root / "ai.fixture.native" / "plugin.json"
        path.write_text(
            json.dumps(json.loads(path.read_text()) | {"name": "Changed native source"})
        )
        current.require_current()
        disable_plugin(
            home=harness.home,
            plugin_id="ai.fixture.native",
            plugin_source_roots=(harness.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            current.require_current()
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_explicit_empty_contextual_profile_keeps_its_contract_and_binding_root(self):
        harness = self.harness(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.replace_profile(harness, function_tool_bindings=SavedToolBindingSet(()))
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        binding = prepared.bind_memory_disabled(computer=self.computer(harness))
        self.assertEqual(binding.payload["execution_profile"], CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(binding.payload["model_contract_id"], "model.infer.contextual_tools.v1")
        self.assertEqual(prepared.projections, ())
        self.assertEqual(
            binding.payload["function_tool_binding_set_digest"], SavedToolBindingSet(()).digest
        )
        self.assertEqual(harness.requests(), [])

    def web_review(self, harness):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{harness.home}"
        generation = harness.mounted.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        service = FunctionToolGrantReviews(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=origin,
            monotonic=lambda: 100.0,
        )
        self.addCleanup(service.close)
        selectors = self.arguments(harness) | dict(
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            verified_authority_scope=scope,
            shell_origin=origin,
            presenter_registry=registry,
            presenter_session_id=session.presenter_session_id,
        )
        request = {
            key: selectors[key]
            for key in (
                "preset_id",
                "expected_revision",
                "computer_allowance",
                "delegation_lifetime_seconds",
                "shell_origin",
                "presenter_session_id",
            )
        } | {"authority_scope": scope}
        return registry, service, selectors, request

    def test_hosted_review_compiles_configuration_once_without_effects_or_resource_leaks(self):
        harness = self.harness()
        _, service, _, request = self.web_review(harness)
        before = harness.events.list_events()
        resources = harness.mounted.computer_resources
        preparations = set(resources._preparations)
        with (
            patch.object(profile_module, "_prepare", wraps=profile_module._prepare) as prepare,
            patch.object(
                profile_module,
                "_compile_configuration",
                wraps=profile_module._compile_configuration,
            ) as compile_configuration,
            patch("socket.getaddrinfo", side_effect=AssertionError("Review performed DNS")),
        ):
            review = service.inspect(**request)
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(compile_configuration.call_count, 1)
        self.assertEqual(review.inspection.preset_revision, harness.preset.revision)
        self.assertEqual(review.inspection.expires_in_seconds, 60)
        self.assertEqual(
            {item.role for item in review.inspection.requirements},
            {"model_tools", "conversation_context", "agent_use", "leaf_effect"},
        )
        self.assertEqual(review.computer_resource_reference, harness.computer_reference)
        self.assertEqual(review.computer_allowance, 1)
        self.assertEqual(review.delegation_lifetime_seconds, 600)
        self.assertEqual(set(service._reviews), {review.inspection.grant_requirements_snapshot_id})
        service.close()
        self.assertEqual(set(resources._preparations), preparations)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_prepared_authority_preserves_normal_constructor_public_role_and_grant_content(self):
        harness = self.harness(native=True)
        _, _, selectors, _ = self.web_review(harness)
        before = harness.events.list_events()

        def public_content(inspection):
            return replace(
                inspection,
                grant_requirements_snapshot_id="",
                requirements=tuple(
                    replace(item, requirement_id="") for item in inspection.requirements
                ),
            )

        with (
            prepare_function_tool_web_roles(**selectors) as roles,
            closing(
                FunctionToolProfileAuthority.from_prepared_roles(roles, monotonic=lambda: 100.0)
            ) as reused,
            closing(
                FunctionToolProfileAuthority(
                    profile=roles.profile,
                    computer=roles.computer,
                    memory=roles.memory,
                    monotonic=lambda: 100.0,
                )
            ) as normal,
        ):
            self.assertIs(reused._binding, roles.binding)
            reused_view, normal_view = reused.inspect(), normal.inspect()
            self.assertEqual(public_content(reused_view), public_content(normal_view))
            self.assertEqual(
                {item.role for item in reused_view.requirements},
                {
                    "model_tools",
                    "conversation_context",
                    "agent_use",
                    "leaf_effect",
                    "native_image_generation",
                    "native_web_search",
                },
            )
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_prepared_authority_refuses_invalid_custody_before_deriving_requirements(self):
        harness = self.harness()
        registry, _, selectors, _ = self.web_review(harness)
        before = harness.events.list_events()
        with patch.object(
            FunctionToolProfileAuthority,
            "_derive",
            side_effect=AssertionError("Invalid role custody reached grant derivation"),
        ) as derive:
            with prepare_function_tool_web_roles(**selectors) as roles:
                expired = replace(
                    roles, _challenge_expires=datetime.now(UTC) - timedelta(seconds=1)
                )
                for value in (object(), expired):
                    with (
                        self.subTest(kind=type(value).__name__),
                        self.assertRaises(FunctionToolAuthorityUnavailable),
                    ):
                        FunctionToolProfileAuthority.from_prepared_roles(value)
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    self.assertRaises(FunctionToolAuthorityUnavailable),
                ):
                    pool.submit(FunctionToolProfileAuthority.from_prepared_roles, roles).result(
                        timeout=10
                    )
            with self.assertRaises(FunctionToolAuthorityUnavailable):
                FunctionToolProfileAuthority.from_prepared_roles(roles)
            with prepare_function_tool_web_roles(**selectors) as roles:
                registry.close()
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    FunctionToolProfileAuthority.from_prepared_roles(roles)
            derive.assert_not_called()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_substituted_prepared_binding_is_rejected_by_final_inspection(self):
        harness = self.harness()
        _, _, selectors, _ = self.web_review(harness)
        before = harness.events.list_events()
        with (
            prepare_function_tool_web_roles(**selectors) as roles,
            prepare_function_tool_web_roles(**(selectors | {"computer_allowance": 2})) as other,
        ):
            self.assertNotEqual(roles.binding, other.binding)
            with closing(
                FunctionToolProfileAuthority.from_prepared_roles(
                    replace(roles, binding=other.binding)
                )
            ) as authority:
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    authority.inspect()
                self.assertEqual(authority._snapshots, {})
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_profile_or_provider_drift_after_factory_prevents_review_publication(self):
        factory = FunctionToolProfileAuthority.from_prepared_roles
        for changed in ("profile", "provider"):
            with self.subTest(changed=changed):
                harness = self.harness()
                _, service, _, request = self.web_review(harness)
                prepared, proceed = Event(), Event()
                authorities = []
                resources = harness.mounted.computer_resources
                preparations = set(resources._preparations)

                def paused_factory(
                    roles, *, authorities=authorities, prepared=prepared, proceed=proceed, **values
                ):
                    authority = factory(roles, **values)
                    authorities.append(authority)
                    prepared.set()
                    if not proceed.wait(15):
                        authority.close()
                        raise AssertionError("Fixture mutation did not release review")
                    return authority

                with (
                    patch.object(
                        FunctionToolProfileAuthority,
                        "from_prepared_roles",
                        side_effect=paused_factory,
                    ),
                    ThreadPoolExecutor(max_workers=1) as pool,
                ):
                    pending = pool.submit(service.inspect, **request)
                    try:
                        self.assertTrue(prepared.wait(15), "Review did not prepare its roles")
                        if changed == "profile":
                            self.replace_profile(harness, display_name="Changed before review")
                        else:
                            disable_plugin(
                                home=harness.home,
                                plugin_id=options_fixture.PROVIDER_PLUGIN,
                                plugin_source_roots=(harness.root,),
                                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                            )
                        after_change = harness.events.list_events()
                    finally:
                        proceed.set()
                    with self.assertRaises(FunctionToolAuthorityUnavailable):
                        pending.result(timeout=15)
                self.assertEqual(len(authorities), 1)
                self.assertEqual(authorities[0]._snapshots, {})
                self.assertTrue(authorities[0]._closed.is_set())
                self.assertEqual(service._reviews, {})
                self.assertEqual(set(resources._preparations), preparations)
                self.assertEqual(harness.events.list_events(), after_change)
                self.assertEqual(harness.requests(), [])
                self.assertFalse(harness.computer_calls.exists())
                service.close()
