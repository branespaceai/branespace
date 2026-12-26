from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from tests.support.substrate.cli import (
    LocalCliTestCase,
    install_lifecycle_record,
    lifecycle_records_and_event_types,
    plugin_source_args,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    @contextmanager
    def _enabled_plugin(self, directory: str, name: str, entrypoints: dict[str, str]):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = root / ".branespace"
            source = root / "plugin-sources"
            manifest = source / directory / "plugin.json"
            plugin_id = f"ai.branespace.{directory}"
            write_manifest(manifest, plugin_id=plugin_id, name=name, entrypoints=entrypoints)
            self.init_cli_home(home)
            install_lifecycle_record(
                home,
                plugin_id=plugin_id,
                name=name,
                state=PluginLifecycleState.ENABLED,
                source_root=str(source.resolve()),
                manifest_path=str(manifest.resolve()),
            )
            yield home, source, plugin_id

    def test_plugins_activate_is_idempotent_for_same_manifest_digest(self) -> None:
        with self._enabled_plugin(
            "fixture.provider", "Fixture Provider", {"python": "fixture_runtime:Plugin"}
        ) as (app_home, source, plugin_id):
            first_code, _, first_stderr = self.run_cli(
                plugin_source_args("activate", app_home, source, plugin_id)
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                plugin_source_args("activate", app_home, source, plugin_id)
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
        with self._enabled_plugin("fixture.blocked", "Blocked Plugin", {}) as (
            app_home,
            source,
            plugin_id,
        ):
            code, stdout, stderr = self.run_cli(
                plugin_source_args("activate", app_home, source, plugin_id)
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.blocked", stdout)
            self.assertIn("failure_code: activation_manifest_invalid", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.failed",))


if __name__ == "__main__":
    unittest.main()
