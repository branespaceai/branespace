"""Disposable native Linux lifecycle rehearsal against explicit plugin sources."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

_PLUGIN_ID = "ai.branespace.provider.computer.local_linux"
_PROVIDER_ID = _PLUGIN_ID + ".current_user"
_CORE_ROOT = Path(__file__).resolve().parents[4]


@unittest.skipUnless(sys.platform == "linux", "requires the native Linux provider envelope")
class NativeLinuxPluginLifecycleTests(unittest.TestCase):
    def test_discover_install_activate_mount_and_resolve_exact_linux_selection(self) -> None:
        # The source-only Docker rehearsal mounts its explicitly supplied plugin
        # catalog here. A native checkout may supply its catalog using this env var.
        catalog = Path(os.environ.get("BRANESPACE_COMPUTER_PLUGIN_ROOT", "/candidate/plugins"))
        source = catalog / "provider.computer.local_linux"
        if not (source / "plugin.json").is_file():
            self.skipTest("explicit native computer plugin source catalog is required")
        roots = (_CORE_ROOT / "plugins", catalog)
        discovery = discover_source_plugins(roots)
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        candidates = [record for record in discovery.records if record.manifest.id == _PLUGIN_ID]
        self.assertEqual(len(candidates), 1)
        manifest = json.loads((source / "plugin.json").read_text())
        artifacts = manifest["runtime_artifacts"]
        self.assertEqual(len(artifacts), len(set(artifacts)))
        self.assertEqual(
            set(artifacts),
            {
                path.relative_to(source).as_posix()
                for path in (source / "branespace_computer_local_linux").rglob("*.py")
            },
        )
        selection = derive_computer_selection_id(
            provider_plugin_id=_PLUGIN_ID,
            provider_id=_PROVIDER_ID,
            provider_resource_id="local_linux.current_user",
        )
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / ".branespace")
            initialize_database(home)
            installed = install_plugin(
                home=home,
                plugin_id=_PLUGIN_ID,
                plugin_source_roots=roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertEqual(installed.version, manifest["version"])
            self.assertFalse(installed.already_installed)
            enabled = enable_plugin(
                home=home,
                plugin_id=_PLUGIN_ID,
                plugin_source_roots=roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(enabled.enabled)
            activated = activate_plugin(
                home=home,
                plugin_id=_PLUGIN_ID,
                plugin_source_roots=roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(activated.activated, activated.failure_detail)
            references: list[str] = []
            # Restart mounting from the same durable activation also proves that
            # selection is stable while the transient resource reference rotates.
            for _ in range(2):
                mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
                try:
                    result = next(
                        value
                        for value in mounted.loading_result.plugin_results
                        if value.plugin_id == _PLUGIN_ID
                    )
                    self.assertEqual(result.state.value, "loaded", result.detail)
                    self.assertEqual(result.provider_ids, (_PROVIDER_ID,))
                    records = mounted.computer_resources.inspection_records(
                        durable_quarantined_physical_resource_lock_ids=(),
                    )
                    self.assertEqual(len(records), 1)
                    record = records[0]
                    self.assertTrue(record.execution_ready, record.unavailable_code)
                    self.assertEqual(record.descriptor.platform_family, "linux")
                    self.assertEqual(record.descriptor.argument_transport_id, "posix_argv")
                    reference = (
                        mounted.computer_resources.resolve_current_resource_reference_for_selection(
                            selection_id=selection,
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                    )
                    self.assertEqual(reference, record.descriptor.resource_reference)
                    references.append(reference)
                finally:
                    asyncio.run(mounted.stop())
            self.assertNotEqual(references[0], references[1])


if __name__ == "__main__":
    unittest.main()
