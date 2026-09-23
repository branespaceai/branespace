"""Release review through real lifecycle/settings commands in disposable homes."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.extensions.domain_records.authority_ceremony import (
    DomainRecordAuthorityCeremony,
    DomainRecordAuthorityCeremonyUnavailable,
)
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.settings import (
    PluginSettingsRevisionConflictError,
    PluginSettingsUnavailableError,
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugin_settings import PLUGIN_SETTINGS_REPLACED_EVENT_TYPE
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from tests.contract.extensions.catalogs.manifests.test_plugin_domain_record_authority_manifest import (
    _manifest_data,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin


class PluginSettingsReleaseReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline_directory = tempfile.TemporaryDirectory()
        baseline_home = Path(cls.baseline_directory.name)
        initialize_database(baseline_home)
        cls.baseline = connect_database(database_path(baseline_home))

    @classmethod
    def tearDownClass(cls):
        cls.baseline.close()
        cls.baseline_directory.cleanup()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.home = root / "home"
        database_path(self.home).parent.mkdir(parents=True)
        with closing(connect_database(database_path(self.home))) as connection:
            self.baseline.backup(connection)
        self.sources = root / "plugins"
        self.plugin = self.sources / "records"
        self.plugin.mkdir(parents=True)
        (self.plugin / "records_provider.py").write_text("def register(context):\n    pass\n")
        self.manifest = _manifest_data()
        self.manifest.update(connection_types=[], capabilities={"provides": [], "requires": []})
        self.manifest["settings_schema"]["properties"]["storage_mode"]["enum"] = ["local"]
        self.manifest["domain_record_authority"]["modes"] = [{"id": "local", "kind": "core_local"}]
        self._activate()
        self.saved = self._save({"storage_mode": "local"}, None)

    def _activate(self):
        (self.plugin / "plugin.json").write_text(json.dumps(self.manifest))
        install_enable_activate_plugin(self.home, self.manifest["id"], self.sources)
        result = activate_plugin(
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=self.manifest["id"],
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertTrue(result.activated, result)

    def _save(self, values, revision):
        return replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=self.manifest["id"],
            settings=values,
            expected_revision=revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def _snapshot(self):
        return get_plugin_settings(home=self.home, plugin_id=self.manifest["id"]).snapshot

    def _events(self):
        with closing(connect_database(database_path(self.home))) as connection:
            return SQLiteEventStore(connection).list_events_by_type(
                event_types=(
                    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                )
            )

    def test_version_only_upgrade_requires_review_then_rebinds_without_granting_authority(self):
        self.manifest["version"] = "1.0.1"
        self._activate()
        self.assertEqual(self._snapshot().revision, self.saved.revision)
        ceremony = DomainRecordAuthorityCeremony(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=None,
            vault=None,
            route_inspector=lambda **_: self.fail(
                "local settings must not inspect remote authority"
            ),
        )
        with self.assertRaises(DomainRecordAuthorityCeremonyUnavailable):
            ceremony.inspect(plugin_id=self.manifest["id"])
        before = len(self._events())
        reviewed = self._save({"storage_mode": "local"}, self.saved.revision)
        self.assertEqual(reviewed.plugin_version, "1.0.1")
        self.assertNotEqual(reviewed.manifest_digest, self.saved.manifest_digest)
        self.assertNotEqual(reviewed.revision, self.saved.revision)
        self.assertEqual(reviewed.settings, self.saved.settings)
        self.assertEqual(ceremony.inspect(plugin_id=self.manifest["id"]).selected_mode_id, "local")
        self.assertEqual(
            [event.event_type for event in self._events()[before:]],
            [PLUGIN_SETTINGS_REPLACED_EVENT_TYPE],
        )
        with self.assertRaises(PluginSettingsRevisionConflictError):
            self._save({"storage_mode": "local"}, self.saved.revision)
        self.assertEqual(self._snapshot().revision, reviewed.revision)

    def test_changed_authority_selector_is_not_reinterpreted_as_a_version_only_update(self):
        self.manifest["version"] = "1.0.1"
        self.manifest["domain_record_authority"]["selector_setting"] = "/new_storage_mode"
        schema = self.manifest["settings_schema"]
        schema["properties"]["new_storage_mode"] = schema["properties"].pop("storage_mode")
        schema["required"] = ["new_storage_mode"]
        self._activate()
        before = self._events()
        with self.assertRaises(PluginSettingsUnavailableError):
            self._save({"new_storage_mode": "local"}, self.saved.revision)
        self.assertEqual(self._snapshot().revision, self.saved.revision)
        self.assertEqual(self._events(), before)

    def test_changed_schema_does_not_acquire_automatic_migration_semantics(self):
        self.manifest["version"] = "1.0.1"
        self.manifest["settings_schema"]["properties"]["label"] = {"type": "string"}
        self._activate()
        with self.assertRaises(PluginSettingsUnavailableError):
            self._save({"storage_mode": "local", "label": "reviewed"}, self.saved.revision)
        self.assertEqual(self._snapshot().revision, self.saved.revision)
