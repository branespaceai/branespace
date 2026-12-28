from __future__ import annotations

import os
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


@contextmanager
def _plugin_paths():
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        yield root / ".branespace", root / "plugin-sources"


class BranespaceCliTests(LocalCliTestCase):
    def _init_with_enabled_plugin(
        self, home: Path, source: Path, manifest: Path, *, plugin_id: str, name: str
    ) -> None:
        self.init_cli_home(home)
        install_lifecycle_record(
            home,
            plugin_id=plugin_id,
            name=name,
            state=PluginLifecycleState.ENABLED,
            source_root=str(source.resolve()),
            manifest_path=str(manifest.resolve()),
        )

    def _preflight(self, home: Path, source: Path) -> str:
        code, stdout, stderr = self.run_cli(plugin_source_args("preflight", home, source))
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        return stdout

    def test_plugins_preflight_reports_source_conflict_blocker(self) -> None:
        with _plugin_paths() as (app_home, plugin_source_root):
            plugin_id = "ai.branespace.fixture.conflicted"
            first_manifest = plugin_source_root / "fixture.conflicted-a" / "plugin.json"
            second_manifest = plugin_source_root / "fixture.conflicted-b" / "plugin.json"
            for manifest in (first_manifest, second_manifest):
                write_manifest(
                    manifest,
                    plugin_id=plugin_id,
                    name="Conflicted Plugin",
                    entrypoints={"python": "fixture_runtime:Plugin"},
                )
            self._init_with_enabled_plugin(
                app_home,
                plugin_source_root,
                first_manifest,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
            )

            stdout = self._preflight(app_home, plugin_source_root)
            self.assertIn("Source manifests: 0 discovered, 0 invalid, 1 conflicts", stdout)
            self.assertIn(f"  conflict: {plugin_id}", stdout)
            self.assertIn(f"    - {first_manifest.resolve()}", stdout)
            self.assertIn(f"    - {second_manifest.resolve()}", stdout)
            self.assertIn("Activation preflight: 0 eligible, 1 blocked, 0 skipped", stdout)
            self.assertIn("  preflight: blocked", stdout)
            self.assertIn("    - source_manifest_conflict:", stdout)

    def test_plugins_preflight_reports_missing_database_without_initializing_home(self) -> None:
        with _plugin_paths() as (app_home, plugin_source_root):
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            stdout = self._preflight(app_home, plugin_source_root)
            self.assertIn("Source manifests: 1 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn(
                "Lifecycle registry: unavailable (plugin configuration storage unavailable)", stdout
            )
            self.assertIn(
                "Activation preflight: unavailable (plugin configuration storage unavailable)",
                stdout,
            )
            self.assertFalse(app_home.exists())

    def test_equivalent_source_root_spellings_keep_release_current_through_restart_loading(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with _plugin_paths() as (app_home, plugin_source_root):
            plugin_dir = plugin_source_root / "fixture.provider"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.canonical_source"
            capability_name = "fixture.canonical_source.observe"
            provider_id = "ai.branespace.fixture.canonical_source.default"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Canonical Source Fixture",
                provides=(capability_name,),
                entrypoints={"python": "canonical_source_runtime:register"},
            )
            (plugin_dir / "canonical_source_runtime.py").write_text(
                "\n".join(
                    (
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id={provider_id!r},",
                        f"        capability_name={capability_name!r},",
                        "        risk_class='low',",
                        "    )",
                        "",
                    )
                ),
                encoding="utf-8",
            )
            relative_source_root = Path(os.path.relpath(plugin_source_root, Path.cwd()))
            self.init_cli_home(app_home)

            install_code, install_stdout, install_stderr = self.run_cli(
                plugin_source_args("install", app_home, plugin_source_root, plugin_id)
            )
            reinstall_code, reinstall_stdout, reinstall_stderr = self.run_cli(
                plugin_source_args("install", app_home, relative_source_root, plugin_id)
            )
            enable_code, enable_stdout, enable_stderr = self.run_cli(
                ["plugins", "enable", plugin_id, "--home", str(app_home)]
            )
            activate_code, activate_stdout, activate_stderr = self.run_cli(
                plugin_source_args("activate", app_home, relative_source_root, plugin_id)
            )

            with load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(relative_source_root,),
            ) as runtime:
                records, event_types = lifecycle_records_and_event_types(app_home)

                self.assertEqual(install_code, 0, install_stdout + install_stderr)
                self.assertEqual(install_stderr, "")
                self.assertEqual(reinstall_code, 0, reinstall_stdout + reinstall_stderr)
                self.assertEqual(reinstall_stderr, "")
                self.assertIn(f"Plugin already installed: {plugin_id}", reinstall_stdout)
                self.assertEqual(enable_code, 0, enable_stdout + enable_stderr)
                self.assertEqual(enable_stderr, "")
                self.assertEqual(activate_code, 0, activate_stdout + activate_stderr)
                self.assertEqual(activate_stderr, "")
                self.assertIn(f"Activated plugin: {plugin_id}", activate_stdout)
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0].source_root, str(plugin_source_root.resolve()))
                self.assertEqual(records[0].manifest_path, str(manifest_path.resolve()))
                self.assertEqual(
                    event_types,
                    (
                        "kernel.plugin.installed",
                        "kernel.plugin.enabled",
                        "kernel.plugin.activation.succeeded",
                    ),
                )
                self.assertEqual(
                    [(item.plugin_id, item.state) for item in runtime.plugin_results],
                    [(plugin_id, PluginRuntimeLoadState.LOADED)],
                )
                self.assertEqual(
                    runtime.active_capabilities.providers_for(capability_name),
                    (provider_id,),
                )


if __name__ == "__main__":
    unittest.main()
