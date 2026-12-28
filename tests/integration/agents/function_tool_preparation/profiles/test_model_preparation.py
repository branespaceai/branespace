"""Saved profiles join the actual mounted model without inference or grants."""

from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import closing
from dataclasses import replace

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
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBindingSet,
)
from tests.integration.agents.function_tools.profiles import test_preset_commands as fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN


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
    harness.mounted = load_and_mount_plugin_runtime(
        home=harness.home, plugin_source_roots=(harness.root,)
    )


class FunctionToolModelPreparationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.FunctionToolPresetCommandTests()
        self.fixture.addCleanup = self.addCleanup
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
