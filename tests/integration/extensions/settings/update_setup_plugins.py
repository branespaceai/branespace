"""Install and update synthetic plugin releases for the setup review."""

from __future__ import annotations

import json

from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.settings import (
    replace_plugin_settings,
)


class PluginReleaseFixture:
    def plugin(self, plugin_id, *, save_settings=True, connection_types=()):
        folder = self.sources / plugin_id
        folder.mkdir()
        (folder / "provider.py").write_text("def register(context):\n    pass\n")
        manifest = {
            "id": plugin_id,
            "name": plugin_id,
            "version": "1.0.0",
            "type": "feature",
            "entrypoints": {"python": "provider:register"},
            "runtime_artifacts": ["provider.py"],
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {
                "type": "object",
                "properties": {"label": {"type": "string"}},
                "required": ["label"],
                "additionalProperties": False,
            },
        }
        self.manifests[plugin_id] = manifest
        if connection_types:
            manifest["connection_types"] = list(connection_types)
        (folder / "plugin.json").write_text(json.dumps(manifest))
        activated = self.activate(plugin_id, (self.sources,))
        self.assertTrue(activated.activated, activated.failure_detail)
        if save_settings:
            return replace_plugin_settings(
                storage_provider=self.provider,
                home=self.home,
                plugin_source_roots=(self.sources,),
                plugin_id=plugin_id,
                settings={"label": "Saved private setting"},
                expected_revision=None,
                command_origin="local.cli",
            )

    def upgrade(self, plugin_id):
        self.manifests[plugin_id]["version"] = "1.0.1"
        (self.sources / plugin_id / "plugin.json").write_text(json.dumps(self.manifests[plugin_id]))
        activated = self.activate(plugin_id, (self.sources,))
        self.assertTrue(activated.activated, activated.failure_detail)
        result = activate_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=plugin_id,
            command_origin="local.cli",
        )
        self.assertTrue(result.activated, result)
