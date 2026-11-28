"""Mounted profile catalogs and previously published runtime selections."""

from __future__ import annotations

import asyncio
import json
import shutil

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.health import (
    RUNTIME_SOURCE_UNCERTAIN_REASON,
    runtime_admission_unavailable_reason,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tools.repository.repository_paths import REPOSITORY_ROOT


class CatalogPublicationChecks:
    def test_new_loading_rejects_source_collision_while_published_route_stays_current(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        manifest = base_manifest_data(
            plugin_id="ai.fixture.unselected_collision",
            plugin_type="feature",
            entrypoints={},
            capabilities={"provides": [], "requires": []},
        )
        for name in ("unselected-first", "unselected-second"):
            folder = harness.root / name
            folder.mkdir()
            (folder / "plugin.json").write_text(json.dumps(manifest))
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared.require_current()
        replacement = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        self.addCleanup(replacement.close)
        self.assertEqual(replacement.source_conflict_count, 1)
        self.assertEqual(
            runtime_admission_unavailable_reason(replacement, caller_plugin_id=None),
            RUNTIME_SOURCE_UNCERTAIN_REASON,
        )
        prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_changed_source_and_staged_bytes_preserve_publication_but_new_loading_rejects(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        before = harness.events.list_events()
        manifest_path = harness.root / "ai.fixture.native" / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        package_path = harness.root / "core.tools" / "plugin.json"
        package = json.loads(package_path.read_text())
        selected = next(
            item
            for item in package["capabilities"]["contracts"]
            if item["contract_id"] == "image.generate.v2"
        )
        selected["semantic_profile"]["document"] += "\nChanged fixture contract."
        stage = verify_plugin_runtime_artifact_stage(
            app_home=harness.home,
            plugin_id="ai.fixture.native",
            runtime_artifact_revision=prepared.image_generation.resolved.activation.runtime_artifact_revision,
        )
        executed = harness.home / "tampered-runtime-executed"
        tampered_runtime = (
            "from pathlib import Path\n"
            f"Path({str(executed)!r}).write_text('executed')\n"
            "raise RuntimeError('changed fixture')\n"
        ).encode()
        for kind, path, replacement in (
            ("manifest", manifest_path, json.dumps(manifest | {"name": "Changed source"}).encode()),
            ("package", package_path, json.dumps(package).encode()),
            (
                "artifact",
                stage.root_path / "runtime.py",
                tampered_runtime,
            ),
        ):
            original, mode = path.read_bytes(), path.stat().st_mode & 0o777
            with self.subTest(kind=kind):
                try:
                    path.chmod(0o600)
                    path.write_bytes(replacement)
                    path.chmod(mode)
                    with self.without_runtime_registration():
                        prepared.require_current()
                    replacement_runtime = load_plugin_runtime_providers(
                        home=harness.home, plugin_source_roots=(harness.root,)
                    )
                    self.addCleanup(replacement_runtime.close)
                    selected_plugin = (
                        "ai.branespace.core.tools" if kind == "package" else "ai.fixture.native"
                    )
                    selected_result = next(
                        item
                        for item in replacement_runtime.plugin_results
                        if item.plugin_id == selected_plugin
                    )
                    self.assertIs(
                        selected_result.state,
                        PluginRuntimeLoadState.FAILED_IMPORT
                        if kind == "artifact"
                        else PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    )
                    self.assertFalse(executed.exists(), "New loading executed unverified bytes")
                    prepared.require_current()
                finally:
                    path.chmod(0o600)
                    path.write_bytes(original)
                    path.chmod(mode)
        with self.without_runtime_registration():
            prepared.require_current()
        after = harness.events.list_events()
        self.assertEqual(after[: len(before)], before)
        failures = after[len(before) :]
        self.assertTrue(failures)
        self.assertTrue(
            all(event.event_type == "core.operational_failure.observed" for event in failures)
        )
        self.assertTrue(
            all(
                event.payload["observation"]["diagnostic_code"] == "plugin_unavailable"
                for event in failures
            )
        )
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_malformed_new_source_blocks_new_admission_without_changing_publication(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        folder = harness.root / "unselected-malformed"
        folder.mkdir()
        (folder / "plugin.json").write_text("{not valid JSON")
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared.require_current()
        replacement = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        self.addCleanup(replacement.close)
        self.assertEqual(replacement.source_error_count, 1)
        self.assertEqual(
            runtime_admission_unavailable_reason(replacement, caller_plugin_id=None),
            RUNTIME_SOURCE_UNCERTAIN_REASON,
        )
        prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_unrelated_failed_registration_does_not_disable_valid_mounted_route(self):
        harness = self.harness()
        plugin_id = "ai.fixture.unrelated_invalid"
        manifest = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={"provides": [], "requires": []},
        )
        manifest["runtime_artifacts"] = ["runtime.py"]
        options_fixture._install(
            harness.root,
            harness.home,
            plugin_id,
            manifest,
            "def register(context):\n    raise ValueError('invalid fixture registration')\n",
        )
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        failures = tuple(item for item in runtime.plugin_results if item.plugin_id == plugin_id)
        self.assertEqual(len(failures), 1)
        self.assertIs(failures[0].state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            prepared.require_current()
        self.assertIs(prepared.agent.generation, runtime)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_mounted_registration_capture_is_not_replaced_by_a_new_unpublished_runtime(self):
        harness = self.harness(native=False)
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.tools", harness.root / "core.tools")
        install_enable_activate_plugin(harness.home, "ai.branespace.core.tools", harness.root)
        plugin_id, provider_id = "ai.fixture.captured_native", "ai.fixture.captured_native.search"
        claim = {
            "steward_plugin_id": "ai.branespace.core.tools",
            "contract_id": WEB_SEARCH_CONTRACT_ID,
            "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
        }
        manifest = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": "web.search", "risk_class": "high", "contract_references": [claim]}
                ],
                "requires": [],
            },
        )
        manifest["runtime_artifacts"] = ["runtime.py"]
        control = harness.home / "fixture-registration-class"
        control.write_text("deterministic_test")
        options_fixture._install(
            harness.root,
            harness.home,
            plugin_id,
            manifest,
            f"""
from pathlib import Path
def handler(request, context):
    raise AssertionError("Preparation cannot invoke the captured native tool")
def register(context):
    captured_class = Path({str(control)!r}).read_text()
    def options(query, operation_context):
        return {{"schema_id": "agent.tool.provider_options.v1", "schema_version": 1,
            "provider_id": {provider_id!r}, "provider_plugin_id": {plugin_id!r},
            "capability_name": "web.search", "options": [{{
                "model_id": "fixture." + captured_class, "availability": "available"}}]}}
    context.provide_capability(provider_id={provider_id!r}, capability_name="web.search",
        risk_class="high", handler=handler)
    context.declare_provider_contract(provider_id={provider_id!r}, **{claim!r})
    context.declare_agent_tool_authority(provider_id={provider_id!r}, capability_name="web.search",
        provider_class=captured_class, data_egress_class="none")
    context.declare_agent_tool_provider_options(provider_id={provider_id!r},
        capability_name="web.search", resolver=options)
""",
        )
        fixture.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            web_search_provider_id=provider_id,
            web_search_provider_plugin_id=plugin_id,
            web_search_model_id="fixture.deterministic_test",
        )
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            control.write_text("local_runtime")
            prepared.require_current()
        self.assertIs(prepared.agent.generation, runtime)
        self.assertEqual(
            prepared.web_search.resolved.authority.provider_class, "deterministic_test"
        )
        self.assertEqual(prepared.web_search.resolved.option.model_id, "fixture.deterministic_test")
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
