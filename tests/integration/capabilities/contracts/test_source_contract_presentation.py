"""Source contract stewards stay inspectable without a false activation workflow."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
    AppPluginListReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import (
    AUTHORIZATION,
    identity_body,
    route_app,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

TOOLS_ID = "ai.branespace.core.tools"


class SourceContractPresentationTests(unittest.TestCase):
    def test_actual_tools_source_remains_identified_through_lifecycle_and_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = ensure_home(root / "home")
            initialize_selected_core(home)
            sources = root / "plugins"
            for name in ("core.tools", "core.models", "core.conversations"):
                target = sources / name
                target.mkdir(parents=True)
                shutil.copyfile(
                    REPOSITORY_ROOT / "plugins" / name / "plugin.json", target / "plugin.json"
                )

            def app():
                return route_app(
                    command=AppPluginLifecycleCommand(
                        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                        app_home=home,
                        plugin_source_roots=(sources,),
                    ),
                    reader=AppPluginListReader(
                        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                        app_home=home,
                        plugin_source_roots=(sources,),
                    ),
                )

            def entries(client):
                response = client.get("/api/v1/plugins")
                self.assertEqual(response.status_code, 200, response.text)
                return {entry["plugin_id"]: entry for entry in response.json()["entries"]}

            with TestClient(app()) as client:
                initial = entries(client)
                self.assertTrue(initial[TOOLS_ID]["source_only"])
                self.assertTrue(initial["ai.branespace.core.models"]["source_only"])
                self.assertFalse(initial["ai.branespace.core.conversations"]["source_only"])
                for phase in ("install", "enable", "activate"):
                    entry = entries(client)[TOOLS_ID]
                    response = client.post(
                        f"/api/v1/plugins/{TOOLS_ID}/{phase}",
                        headers=AUTHORIZATION,
                        json=identity_body(entry),
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                self.assertFalse(response.json()["activated"])
                self.assertEqual(response.json()["failure_code"], "activation_manifest_invalid")
                failed = entries(client)[TOOLS_ID]
                self.assertTrue(failed["source_only"])
                self.assertTrue(failed["enabled"])
                self.assertFalse(failed["runtime_loaded"])
                # A changed source must not disguise an older still-mounted runtime.
                loaded = AppPluginListReader(
                    storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                    app_home=home,
                    plugin_source_roots=(sources,),
                    runtime_loaded_plugin_ids=(TOOLS_ID,),
                ).list_plugins()
                self.assertFalse(
                    next(e for e in loaded.entries if e.plugin_id == TOOLS_ID).source_only
                )

            with TestClient(app()) as client:
                restarted = entries(client)[TOOLS_ID]
                self.assertTrue(restarted["source_only"])
                self.assertTrue(restarted["enabled"])
                response = client.post(
                    f"/api/v1/plugins/{TOOLS_ID}/disable",
                    headers=AUTHORIZATION,
                    json=identity_body(restarted),
                )
                self.assertEqual(response.status_code, 200, response.text)
                disabled = entries(client)[TOOLS_ID]
                self.assertTrue(disabled["source_only"])
                self.assertTrue(disabled["source_discovered"])
                self.assertFalse(disabled["enabled"])
                self.assertFalse(disabled["activated"])
                duplicate = sources / "duplicate" / "plugin.json"
                duplicate.parent.mkdir()
                shutil.copyfile(sources / "core.tools" / "plugin.json", duplicate)
                self.assertFalse(entries(client)[TOOLS_ID]["source_only"])
                duplicate.unlink()
                (sources / "core.tools" / "plugin.json").unlink()
                missing = entries(client)[TOOLS_ID]
                self.assertFalse(missing["source_only"])
                self.assertFalse(missing["source_discovered"])
