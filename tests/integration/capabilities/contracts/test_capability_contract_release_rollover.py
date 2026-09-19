from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.services.extensions.management.contract_inspection.queries import (
    list_plugin_contracts,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import list_plugins
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleState,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    MISSING_CONTRACT,
)

PLUGIN_ID = "ai.branespace.fixture.release_rollover"
CAPABILITY_NAME = "fixture.release.compute"
OLD_PROVIDER_ID = "fixture.release.compute.old"
NEW_PROVIDER_ID = "fixture.release.compute.new"


class CapabilityContractReleaseRolloverTests(unittest.TestCase):
    def test_changed_release_requires_explicit_reactivation_and_fresh_runtime_mount(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            old_source_root = root / "plugins-old"
            new_source_root = root / "plugins-new"
            initialize_database(app_home)

            old_manifest_path = write_plugin_release(
                old_source_root,
                version="0.1.0",
                runtime_module="old_release_runtime",
                provider_id=OLD_PROVIDER_ID,
                include_unresolved_reference=False,
            )
            old_manifest = load_plugin_manifest(old_manifest_path)
            old_digest = manifest_contract_digest(old_manifest)

            installed = install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(old_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            enabled = enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            old_activation = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(old_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            old_mount = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(old_source_root,),
            )

            self.assertEqual(installed.state, PluginLifecycleState.INSTALLED.value)
            self.assertEqual(enabled.state, PluginLifecycleState.ENABLED.value)
            self.assertTrue(old_activation.activated)
            self.assertEqual(old_activation.manifest_digest, old_digest)
            self.assertEqual(
                old_mount.loading_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (OLD_PROVIDER_ID,),
            )

            new_manifest_path = write_plugin_release(
                new_source_root,
                version="0.1.1",
                runtime_module="new_release_runtime",
                provider_id=NEW_PROVIDER_ID,
                include_unresolved_reference=True,
            )
            new_manifest = load_plugin_manifest(new_manifest_path)
            new_digest = manifest_contract_digest(new_manifest)
            self.assertNotEqual(new_digest, old_digest)

            source_contracts = list_plugin_contracts(plugin_source_roots=(new_source_root,))
            self.assertEqual(source_contracts.capability_contract_reference_count, 1)
            self.assertFalse(source_contracts.capability_contract_all_references_resolved)
            unresolved_reference = source_contracts.capability_contract_references[0]
            self.assertFalse(unresolved_reference.reference_resolved)
            self.assertEqual(unresolved_reference.failure_codes, (MISSING_CONTRACT,))

            replacement = install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(new_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            stale_listing = list_plugins(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            ).entries[0]
            stale_mount = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            )

            self.assertTrue(replacement.release_replaced)
            self.assertEqual(replacement.version, "0.1.1")
            self.assertEqual(replacement.state, PluginLifecycleState.INSTALLED.value)
            self.assertEqual(stale_listing.lifecycle_state, PluginLifecycleState.INSTALLED.value)
            self.assertFalse(stale_listing.enabled)
            self.assertFalse(stale_listing.activated)
            self.assertEqual(
                stale_mount.loading_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (),
            )
            self.assertIs(
                stale_mount.loading_result.plugin_results[0].state,
                PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
            )
            self.assertEqual(
                old_mount.loading_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (OLD_PROVIDER_ID,),
            )

            reenabled = enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )
            enabled_but_stale = list_plugins(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            ).entries[0]
            enabled_but_stale_mount = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            )

            self.assertEqual(reenabled.state, PluginLifecycleState.ENABLED.value)
            self.assertTrue(enabled_but_stale.enabled)
            self.assertFalse(enabled_but_stale.activated)
            self.assertEqual(
                enabled_but_stale_mount.loading_result.active_capabilities.providers_for(
                    CAPABILITY_NAME
                ),
                (),
            )

            new_activation = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(new_source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="test-user",
            )

            self.assertTrue(new_activation.activated)
            self.assertFalse(new_activation.already_activated)
            self.assertTrue(new_activation.event_appended)
            self.assertEqual(new_activation.manifest_digest, new_digest)

            with closing(connect_database(database_path(app_home))) as connection:
                persisted_lifecycle = SQLitePluginLifecycleStore(connection).get(PLUGIN_ID)
                activation_events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    )
                )

            self.assertIsNotNone(persisted_lifecycle)
            self.assertEqual(persisted_lifecycle.version, "0.1.1")
            self.assertIs(persisted_lifecycle.state, PluginLifecycleState.ENABLED)
            persisted_status = activation_statuses_from_events(activation_events)[PLUGIN_ID]
            self.assertTrue(persisted_status.activated)
            self.assertEqual(persisted_status.version, "0.1.1")
            self.assertEqual(persisted_status.manifest_path, str(new_manifest_path))
            self.assertEqual(persisted_status.manifest_digest, new_digest)

            current_listing = list_plugins(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            ).entries[0]
            fresh_mount = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(new_source_root,),
            )

            self.assertTrue(current_listing.activated)
            self.assertEqual(
                fresh_mount.loading_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (NEW_PROVIDER_ID,),
            )
            self.assertEqual(
                [
                    (item.plugin_id, item.manifest_digest)
                    for item in fresh_mount.loading_result.activated_manifest_digests
                ],
                [(PLUGIN_ID, new_digest)],
            )
            self.assertEqual(
                old_mount.loading_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (OLD_PROVIDER_ID,),
            )


def write_plugin_release(
    source_root: Path,
    *,
    version: str,
    runtime_module: str,
    provider_id: str,
    include_unresolved_reference: bool,
) -> Path:
    plugin_dir = source_root / "release-rollover"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / f"{runtime_module}.py").write_text(
        "\n".join(
            (
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    provided_capability: dict[str, object] = {
        "name": CAPABILITY_NAME,
        "risk_class": "low",
    }
    if include_unresolved_reference:
        provided_capability["contract_references"] = [
            {
                "steward_plugin_id": "ai.branespace.fixture.missing_contracts",
                "contract_id": "fixture.release.compute.v1",
                "contract_digest": "sha256:" + "a" * 64,
            }
        ]
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        json.dumps(
            {
                "id": PLUGIN_ID,
                "name": "Release Rollover Fixture",
                "version": version,
                "type": "provider",
                "entrypoints": {"python": f"{runtime_module}:register"},
                "capabilities": {
                    "provides": [provided_capability],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return manifest_path


if __name__ == "__main__":
    unittest.main()
