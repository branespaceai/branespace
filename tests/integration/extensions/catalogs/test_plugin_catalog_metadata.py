from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins import catalog_metadata
from branespace.app.runtime.plugins.catalog_metadata import read_plugin_catalog_metadata
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginListReader,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import route_app
from tests.support.architecture.paths import PROJECT_ROOT


class PluginCatalogMetadataTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "plugins" / "settings"
        self.directory.mkdir(parents=True)
        self.manifest = self.directory / "plugin.json"
        self.manifest.write_bytes((PROJECT_ROOT / "plugins/core.settings/plugin.json").read_bytes())
        self.plugin_id = json.loads(self.manifest.read_text())["id"]
        self.sidecar = self.directory / "catalog.json"
        self.metadata = {
            "schema_version": 1,
            "plugin_id": self.plugin_id,
            "summary": "Shared settings contracts.",
            "description": "Defines settings contracts. Does not configure a provider for you.",
        }

    def write(self, value=None):
        self.sidecar.write_text(json.dumps(self.metadata if value is None else value))

    def read(self):
        return read_plugin_catalog_metadata(self.manifest, self.plugin_id)

    def test_list_uses_one_detached_snapshot_for_list_and_reconciliation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from tests.integration.connections.test_connection_onboarding import (
            OPENAI_PLUGIN_ID,
            activate_openai_plugin,
        )
        from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS

        home = self.root / "home"
        initialize_selected_core(home)
        activate_openai_plugin(home)
        selected = select_core_storage(home)
        self.addCleanup(selected.close)
        provider = selected.conversation_storage()
        active = calls = 0

        class TrackedProvider:
            @contextmanager
            def session(self, **kwargs):
                nonlocal active, calls
                with provider.session(**kwargs) as session:
                    active += 1
                    calls += 1
                    try:
                        yield session
                    finally:
                        active -= 1

        runtime = SimpleNamespace(
            loading_result=SimpleNamespace(
                plugin_results=(),
                activated_manifest_digests=(),
                _publication_metadata=None,
            )
        )
        reader = AppPluginListReader(
            storage_provider=TrackedProvider(),
            app_home=home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            mounted_runtime=runtime,
        )
        expected = reader.list_plugins()
        self.assertEqual(calls, 1)
        entry = next(item for item in expected.entries if item.plugin_id == OPENAI_PLUGIN_ID)
        self.assertTrue(entry.activated)
        self.assertTrue(entry.runtime_reconciliation_required)

        def mutate_after_acquisition(roots):
            self.assertEqual(active, 0)
            disable_plugin(
                home=home,
                plugin_id=OPENAI_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=provider,
            )
            return discover_source_plugins(roots)

        with patch(
            "branespace.app.server.features.extensions.plugin_management.composition."
            "discover_source_plugins",
            side_effect=mutate_after_acquisition,
        ):
            self.assertEqual(reader.list_plugins(), expected)
        current = reader.list_plugins()
        entry = next(item for item in current.entries if item.plugin_id == OPENAI_PLUGIN_ID)
        self.assertFalse(entry.activated)
        self.assertIsNone(entry.runtime_reconciliation_required)

    def test_http_inspection_changes_prose_without_release_or_lifecycle_changes(self):
        reader = AppPluginListReader(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.root / "home")),
            app_home=self.root / "home",
            plugin_source_roots=(self.root / "plugins",),
        )
        with TestClient(route_app(command=object(), reader=reader)) as client:
            before = client.get("/api/v1/plugins").json()["entries"][0]
            self.write()
            after = client.get("/api/v1/plugins").json()["entries"][0]
            self.assertEqual(after.pop("summary"), self.metadata["summary"])
            self.assertEqual(after.pop("description"), self.metadata["description"])
            self.assertIsNone(before.pop("summary"))
            self.assertIsNone(before.pop("description"))
            self.assertEqual(after, before)
        self.assertFalse((self.root / "home").exists())

    def test_missing_native_flags_omit_optional_prose_without_reading_files(self):
        self.write()
        for field in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"):
            native = SimpleNamespace(
                **{name: 1 for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK")},
                O_RDONLY=os.O_RDONLY,
                open=Mock(),
            )
            delattr(native, field)
            with self.subTest(field=field), patch.object(catalog_metadata, "os", native):
                self.assertEqual(self.read(), {})
                native.open.assert_not_called()
        reader = AppPluginListReader(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.root / "home")),
            app_home=self.root / "home",
            plugin_source_roots=(self.root / "plugins",),
        )
        with (
            patch.object(catalog_metadata, "os", native),
            TestClient(route_app(command=object(), reader=reader)) as client,
        ):
            response = client.get("/api/v1/plugins")
            self.assertEqual(response.status_code, 200, response.text)
            entry = response.json()["entries"][0]
            self.assertEqual(entry["plugin_id"], self.plugin_id)
            self.assertIsNone(entry["summary"])
            self.assertIsNone(entry["description"])
        self.assertFalse((self.root / "home").exists())

    def test_unsupported_directory_descriptor_access_omits_optional_prose(self):
        self.write()
        with patch.object(catalog_metadata.os, "open", side_effect=NotImplementedError):
            self.assertEqual(self.read(), {})

    def test_rejects_missing_malformed_wrong_identity_duplicate_keys_and_unbounded_prose(self):
        self.assertEqual(self.read(), {})
        for value in (
            [],
            self.metadata | {"plugin_id": "another.plugin"},
            self.metadata | {"schema_version": True},
            self.metadata | {"command": "do not run"},
            self.metadata | {"summary": "é" * 257},
            self.metadata | {"description": "x" * 4097},
            self.metadata | {"summary": "bad\x00text"},
        ):
            with self.subTest(value=type(value).__name__):
                self.write(value)
                self.assertEqual(self.read(), {})
        for text in ("{", '{"schema_version":1,"schema_version":1}', " " * 8193):
            self.sidecar.write_text(text)
            self.assertEqual(self.read(), {})

    def test_does_not_follow_links_or_block_on_nonregular_files(self):
        external = self.root / "external.json"
        external.write_text(json.dumps(self.metadata))
        self.sidecar.symlink_to(external)
        self.assertEqual(self.read(), {})
        self.sidecar.unlink()
        os.mkfifo(self.sidecar)
        self.assertEqual(self.read(), {})

    def test_existing_registry_directory_can_own_prose_without_ambiguous_precedence(self):
        registry = self.directory / "registry"
        registry.mkdir()
        (registry / "catalog.json").write_text(json.dumps(self.metadata))
        self.assertEqual(self.read()["summary"], self.metadata["summary"])
        self.write(self.metadata | {"summary": "Root catalog takes precedence."})
        self.assertEqual(self.read()["summary"], "Root catalog takes precedence.")
        self.sidecar.write_text("{")
        self.assertEqual(self.read(), {})

    def test_registry_directory_and_its_prose_cannot_redirect_to_external_files(self):
        external = self.root / "registry"
        external.mkdir()
        (external / "catalog.json").write_text(json.dumps(self.metadata))
        registry = self.directory / "registry"
        registry.symlink_to(external, target_is_directory=True)
        self.assertEqual(self.read(), {})
        registry.unlink()
        registry.mkdir()
        (registry / "catalog.json").symlink_to(external / "catalog.json")
        self.assertEqual(self.read(), {})

    def test_core_catalog_has_owner_descriptions_for_every_declared_plugin(self):
        for manifest in (PROJECT_ROOT / "plugins").glob("*/plugin.json"):
            with self.subTest(plugin=manifest.parent.name):
                plugin_id = json.loads(manifest.read_text())["id"]
                self.assertEqual(
                    set(read_plugin_catalog_metadata(manifest, plugin_id)),
                    {"summary", "description"},
                )


if __name__ == "__main__":
    unittest.main()
