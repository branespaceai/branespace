from __future__ import annotations

import sys
import unittest

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
)
from tests.integration.extensions.runtime_core.runtime_fixtures import (
    handlerless_provider_source,
    plugin_tree,
    write_chat_manifest,
)
from tests.support.extensions.runtime_loading import (
    activate_plugins,
    load_runtime,
    write_runtime_module,
)
from tests.support.substrate.home import initialized_home


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_loading_restores_sys_path_after_runtime_mutation(self) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "path-mutating"
            (plugin_dir / "helpers").mkdir(parents=True, exist_ok=True)
            write_runtime_module(
                plugin_dir,
                "path_mutating_runtime",
                "\n".join(
                    [
                        "import sys",
                        "from pathlib import Path",
                        "",
                        "def register(context):",
                        "    plugin_dir = Path(__file__).parent",
                        "    sys.path.insert(0, str(plugin_dir))",
                        "    sys.path.insert(0, str(plugin_dir / 'helpers'))",
                        "    context.provide_capability(",
                        "        provider_id='fixture.path_mutating.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_chat_manifest(
                plugin_dir, "ai.branespace.fixture.path_mutating", "path_mutating_runtime:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, manifest_path)

            original_sys_path = tuple(sys.path)
            try:
                result = load_runtime(app_home, plugin_root, cleanup)

                self.assertEqual(tuple(sys.path), original_sys_path)
            finally:
                sys.path[:] = original_sys_path

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.path_mutating.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            result.plugin_results[0].provider_ids,
            ("fixture.path_mutating.chat",),
        )

    def _assert_provider_conflict(
        self,
        *plugins: tuple[str, str, str],
        survivor: tuple[str, str],
        rejected: tuple[str, ...],
        conflict_id: str,
        reason: str = "provider is already registered",
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            manifests = []
            for directory, plugin_id, source in plugins:
                plugin_dir = plugin_root / directory
                write_runtime_module(plugin_dir, "runtime", source)
                manifests.append(write_chat_manifest(plugin_dir, plugin_id, "runtime:register"))
            app_home = initialized_home(root)
            activate_plugins(app_home, *manifests)
            result = load_runtime(app_home, plugin_root, cleanup)

        valid_plugin, valid_provider = survivor
        registry = result.active_capabilities
        self.assertEqual(registry.providers_for("model.chat.infer"), (valid_provider,))
        self.assertEqual(
            {
                item.provider_id: item.provider_plugin_id
                for item in registry.descriptors_for("model.chat.infer")
            },
            {valid_provider: valid_plugin},
        )
        results = {item.plugin_id: item for item in result.plugin_results}
        self.assertEqual(results[valid_plugin].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(results[valid_plugin].provider_ids, (valid_provider,))
        for plugin_id in rejected:
            item = results[plugin_id]
            self.assertEqual(item.state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
            self.assertEqual(item.provider_ids, ())
            self.assertIn(reason, item.detail)
            self.assertIn(conflict_id, item.detail)

    def test_runtime_loading_provider_id_collision_fails_only_descriptor_owner(
        self,
    ) -> None:
        valid = handlerless_provider_source("fixture.valid_collision.chat")
        collision = handlerless_provider_source("ai.branespace.fixture.valid_collision")
        self._assert_provider_conflict(
            ("valid-collision", "ai.branespace.fixture.valid_collision", valid),
            ("bad-collision", "ai.branespace.fixture.bad_collision", collision),
            survivor=("ai.branespace.fixture.valid_collision", "fixture.valid_collision.chat"),
            rejected=("ai.branespace.fixture.bad_collision",),
            conflict_id="ai.branespace.fixture.valid_collision",
            reason="provider id conflicts with active plugin",
        )
