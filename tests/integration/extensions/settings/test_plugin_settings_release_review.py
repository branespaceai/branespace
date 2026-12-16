"""Release review through real lifecycle/settings commands in disposable homes."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.domain_records.authority_ceremony import (
    DomainRecordAuthorityCeremony,
    DomainRecordAuthorityCeremonyUnavailable,
)
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.settings import (
    PluginSettingsReleaseReviewError,
    PluginSettingsRevisionConflictError,
    PluginSettingsUnavailableError,
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.extensions.plugin_settings import PLUGIN_SETTINGS_REPLACED_EVENT_TYPE
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.contract.extensions.catalogs.manifests.test_plugin_domain_record_authority_manifest import (
    _manifest_data,
)
from tests.contract.extensions.catalogs.manifests.test_tool_result_views import (
    declaration as result_view,
)
from tests.support.capabilities.capability_contract_fixture import valid_package_value
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider


class PluginSettingsReleaseReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.home = root / "home"
        initialize_selected_core(self.home)
        self.sources = root / "plugins"
        self.plugin = self.sources / "records"
        self.plugin.mkdir(parents=True)
        (self.plugin / "records_provider.py").write_text("def register(context):\n    pass\n")
        self.manifest = _manifest_data()
        self.manifest["connection_types"] = []
        self._set_contract(valid_package_value())
        self.manifest["provider_runtime_artifacts"] = [
            {
                "provider_id": "fixture.embeddings",
                "capability_name": "model.embed",
                "artifact_paths": ["records_provider.py"],
            }
        ]
        self.manifest["settings_schema"]["properties"]["storage_mode"]["enum"] = ["local"]
        self.manifest["settings_schema"]["properties"]["caption"] = {"type": "string"}
        self.manifest["domain_record_authority"]["modes"] = [{"id": "local", "kind": "core_local"}]
        self._activate()
        self.saved = self._save({"storage_mode": "local"}, None)

    def _set_contract(self, package):
        (contract,) = parse_capability_contract_packages([package])
        owner = self.manifest["id"]
        reference = dict(
            steward_plugin_id=owner,
            contract_id=contract.contract_id,
            contract_digest=capability_contract_digest(steward_plugin_id=owner, package=contract),
        )
        self.manifest["capabilities"] = dict(
            contracts=[package],
            provides=[
                dict(name="model.embed", risk_class="high"),
                dict(name="fixture.run", risk_class="high", contract_references=[reference]),
            ],
            requires=[],
        )
        return reference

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

    def _save(self, values, revision, *, reviewed=False):
        return replace_plugin_settings(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=self.manifest["id"],
            settings=values,
            expected_revision=revision,
            expected_manifest_digest=(
                manifest_contract_digest(PluginManifest.from_mapping(self.manifest))
                if reviewed
                else None
            ),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def _snapshot(self):
        return get_plugin_settings(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_id=self.manifest["id"],
        ).snapshot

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
            storage_provider=sqlite_storage_provider(self.home),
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
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save({"new_storage_mode": "local"}, self.saved.revision, reviewed=True)
        self.assertEqual(self._snapshot().revision, self.saved.revision)
        self.assertEqual(self._events(), before)

    def test_changed_schema_does_not_acquire_automatic_migration_semantics(self):
        self.manifest["version"] = "1.0.1"
        self.manifest["settings_schema"]["properties"]["label"] = {"type": "string"}
        self._activate()
        with self.assertRaises(PluginSettingsUnavailableError):
            self._save({"storage_mode": "local", "label": "reviewed"}, self.saved.revision)
        self.assertEqual(self._snapshot().revision, self.saved.revision)
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(self.saved.settings, self.saved.revision, reviewed=True)

    def test_reviewed_packaging_update_keeps_exact_values_and_requires_fresh_revision(self):
        self.manifest["version"] = "1.0.1"
        (self.plugin / "renderer.js").write_text("export {}")
        self.manifest["runtime_artifacts"].append("renderer.js")
        self.manifest["provider_runtime_artifacts"][0]["artifact_paths"].append("renderer.js")
        self._activate()
        before = self._events()
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(self.saved.settings, self.saved.revision)
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(
                {**self.saved.settings, "caption": "changed"}, self.saved.revision, reviewed=True
            )
        self.assertEqual(self._events(), before)
        result = self._save(self.saved.settings, self.saved.revision, reviewed=True)
        self.assertEqual(result.settings, self.saved.settings)
        self.assertEqual(result.plugin_version, "1.0.1")
        self.assertEqual(
            [e.event_type for e in self._events()[len(before) :]],
            [PLUGIN_SETTINGS_REPLACED_EVENT_TYPE],
        )
        with self.assertRaises(PluginSettingsRevisionConflictError):
            self._save(self.saved.settings, self.saved.revision, reviewed=True)

    def test_reviewed_result_view_upgrade_keeps_settings_without_granting_tool_access(self):
        previous = (self.plugin / "plugin.json").read_bytes()
        package = valid_package_value()
        package["contract_id"] = "fixture.run.v2"
        package["response_schema"]["schema_id"] = "fixture.run.response.v2"
        package["response_schema"]["schema"].update(
            properties={"presentation_json": {"type": "string"}}, required=["presentation_json"]
        )
        view = result_view()
        view["tool_result_access"].update(
            provider_id=self.manifest["id"] + ".query",
            capability_name="fixture.run",
            contract_reference=self._set_contract(package),
        )
        self.manifest.update(version="1.0.1", view_types=[view])
        self.manifest["runtime_artifacts"].append(view["script_path"])
        script = self.plugin / view["script_path"]
        script.parent.mkdir()
        script.write_text("(() => {})();")
        self._activate()
        before = len(self._events())
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(self.saved.settings, self.saved.revision, reviewed=True)
        digest = self.saved.manifest_digest.removeprefix("sha256:")
        evidence = self.plugin / f"settings-{digest}.json"
        evidence.write_bytes((self.plugin / "plugin.json").read_bytes())
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(self.saved.settings, self.saved.revision, reviewed=True)
        evidence.write_bytes(previous)
        result = self._save(self.saved.settings, self.saved.revision, reviewed=True)
        self.assertEqual(result.settings, self.saved.settings)
        self.assertEqual(result.plugin_version, "1.0.1")
        self.assertEqual(
            [e.event_type for e in self._events()[before:]], [PLUGIN_SETTINGS_REPLACED_EVENT_TYPE]
        )

    def test_missing_previous_stage_cannot_authorize_a_packaging_renewal(self):
        (prior_stage,) = (self.home / "runtime_artifacts").iterdir()
        self.manifest["version"] = "1.0.1"
        (self.plugin / "renderer.js").write_text("export {}")
        self.manifest["runtime_artifacts"].append("renderer.js")
        self._activate()
        prior_stage.rename(prior_stage.with_name("unavailable-stage"))
        before = self._events()
        with self.assertRaises(PluginSettingsReleaseReviewError):
            self._save(self.saved.settings, self.saved.revision, reviewed=True)
        self.assertEqual(self._events(), before)
