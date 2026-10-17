from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from tests.support.substrate.cli import (
    LocalCliTestCase,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_plugins_activate_is_idempotent_for_same_manifest_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )

            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                entrypoints={},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root.resolve()),
                manifest_path=str(manifest_path.resolve()),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.blocked",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.blocked", stdout)
            self.assertIn("failure_code: activation_manifest_invalid", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.failed",))


if __name__ == "__main__":
    unittest.main()
